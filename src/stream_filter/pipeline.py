import asyncio
import time
import uuid
from contextlib import suppress

from stream_filter.decision.cascade_router import ACTION_INSTRUCTIONS, CascadeRouter
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.filter.buffers import FastBuffer, KeptSegment, SlowBuffer
from stream_filter.filter.threshold_policy import ThresholdPolicy
from stream_filter.llm.summarizer import Summarizer
from stream_filter.segmenter.buffer_manager import BufferManager
from stream_filter.state.session import SessionState
from stream_filter.state.topic_tracker import TopicTracker


class EventBus:
    """进程内事件总线：保留最近历史，支持游标续传与历史缺失提示。"""

    def __init__(self, history: int = 500):
        if history < 1:
            raise ValueError("事件历史容量必须大于零")
        self._subscribers: set[asyncio.Queue] = set()
        self._history: list[dict] = []
        self._history_max = history
        self._stream_id = uuid.uuid4().hex
        self._seq = 0

    def subscribe(self, last_event_id: str | None = None) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=self._history_max + 1)
        start = 0
        if last_event_id:
            for index, event in enumerate(self._history):
                if event["event_id"] == last_event_id:
                    start = index + 1
                    break
            else:
                queue.put_nowait(self._gap("cursor_unavailable"))
        for event in self._history[start:]:
            queue.put_nowait(event)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    def publish(self, event: dict) -> None:
        self._seq += 1
        event = {**event, "event_id": f"{self._stream_id}:{self._seq}"}
        self._history.append(event)
        if len(self._history) > self._history_max:
            self._history = self._history[-self._history_max :]
        for queue in list(self._subscribers):
            if queue.full():
                # 慢设备重建最近视图，明确提示历史缺失，避免静默丢失行动项。
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(self._gap("slow_consumer"))
                for retained in self._history:
                    queue.put_nowait(retained)
            else:
                queue.put_nowait(event)

    def _gap(self, reason: str) -> dict:
        return {
            "type": "stream_gap",
            "reason": reason,
            "retained": len(self._history),
        }


class FilterPipeline:
    """全链路编排：ASR 事件进，界面事件出。

    三个原语的推理在线程池里跑（onnxruntime 是同步调用），不阻塞事件循环。
    """

    def __init__(
        self,
        config: dict,
        engine: LayaEngine,
        summarizer: Summarizer | None = None,
        thresholds: dict | None = None,
    ):
        from stream_filter.config import load_thresholds

        thresholds = thresholds or load_thresholds()
        self.config = config
        self.engine = engine
        self.router = CascadeRouter(
            engine, thresholds, config["session"].get("action_instructions", ACTION_INSTRUCTIONS)
        )
        self.policy = ThresholdPolicy(thresholds)
        self.summarizer = summarizer
        self.segmenter = BufferManager(config["segmenter"])
        self.tracker = TopicTracker(config["session"]["topics"])
        self.fast = FastBuffer(config["filter"]["fast_buffer_lines"])
        self.slow = SlowBuffer(
            config["filter"]["slow_flush_sentences"], config["filter"]["slow_flush_seconds"]
        )
        self.session = SessionState(session_id=uuid.uuid4().hex[:12], started_at=time.time())
        self.bus = EventBus()
        self._summarizing = False
        self._timer_task: asyncio.Task | None = None
        # 决策与 ASR 摄入解耦：推理耗时不阻塞转写流，避免长尾静默误触分片器超时
        self._decision_queue: asyncio.Queue[tuple[str, list[int]]] = asyncio.Queue()
        self._transcript: list[dict] = []
        self._pending_source_ids: list[int] = []
        self._worker_task: asyncio.Task | None = None

    def start(self) -> None:
        self._worker_task = asyncio.create_task(self._decision_worker())
        self._timer_task = asyncio.create_task(self._timer_loop())

    async def stop(self) -> None:
        tasks = [task for task in (self._timer_task, self._worker_task) if task is not None]
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                raise result

    async def _decision_worker(self) -> None:
        while True:
            text, source_ids = await self._decision_queue.get()
            try:
                await self._decide(text, source_ids)
            finally:
                self._decision_queue.task_done()

    async def drain(self) -> None:
        """等决策队列清空。文件转写收尾时调用，保证统计完整。"""
        if self._worker_task is None or self._timer_task is None:
            raise RuntimeError("处理流程尚未启动")
        joined = asyncio.create_task(self._decision_queue.join())
        try:
            done, _ = await asyncio.wait(
                {joined, self._worker_task, self._timer_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in (self._worker_task, self._timer_task):
                if task in done:
                    await task
                    raise RuntimeError("处理任务提前终止")
            await joined
        finally:
            joined.cancel()
            with suppress(asyncio.CancelledError):
                await joined

    async def finish_input(self) -> None:
        for text in self.segmenter.finish():
            self._decision_queue.put_nowait((text, list(self._pending_source_ids)))
        self._pending_source_ids.clear()
        await self.drain()

    def transcript(self) -> list[dict]:
        return self._transcript

    async def push_asr_event(self, event) -> None:
        for task in (self._worker_task, self._timer_task):
            if task is not None and task.done():
                task.result()
                raise RuntimeError("处理任务提前终止")
        if event.kind == "partial":
            self.bus.publish({"type": "partial", "text": event.text})
            return
        source_id = len(self._transcript) + 1
        raw = {
            "type": "transcript",
            "session_id": self.session.session_id,
            "source_id": source_id,
            "text": event.text,
            "start": event.start,
            "end": event.end,
            "media_id": event.media_id,
            "decisions": [],
        }
        self._transcript.append(raw)
        self.bus.publish(raw)
        if event.final_sentence:
            self._decision_queue.put_nowait((event.text, [source_id]))
        else:
            self._pending_source_ids.append(source_id)
            for text in self.segmenter.feed(event.text):
                self._decision_queue.put_nowait((text, list(self._pending_source_ids)))
            if not self.segmenter.pending:
                self._pending_source_ids.clear()

    async def _decide(self, text: str, source_ids: list[int]) -> None:
        effective = self.policy.effective()
        decision = await asyncio.to_thread(self.router.decide, text, self.tracker.topics, effective)
        now = time.time()
        record = self.session.record(text, decision, now)
        switch = self.tracker.observe(decision.topic)
        event = {
            "type": "decision",
            "session_id": self.session.session_id,
            "seq": record.seq,
            "text": text,
            "label": decision.label,
            "topic": decision.topic,
            "density": decision.density,
            "action_item": decision.action_item,
            "action_probability": decision.action_probability,
            "reasons": decision.reasons,
            "latency_ms": round(decision.latencies_ms, 1),
            "details": decision.details,
            "source_ids": source_ids,
            "start": self._transcript[source_ids[0] - 1]["start"] if source_ids else None,
            "end": self._transcript[source_ids[-1] - 1]["end"] if source_ids else None,
        }
        for source_id in source_ids:
            self._transcript[source_id - 1]["decisions"].append(event)
        self.bus.publish(event)
        if switch:
            self.bus.publish({"type": switch.pop("event"), **switch})

        if decision.label != "filtered":
            kept = KeptSegment(
                text=text,
                topic=decision.topic,
                label=decision.label,
                action_item=decision.action_item,
                seq=record.seq,
                density=decision.density,
            )
            self.fast.push(kept)
            flush = self.slow.push(kept)
            if switch and self.slow.push_topic_switch():
                flush = True
            if flush:
                await self._summarize()

    async def _summarize(self) -> None:
        if not self.summarizer or self._summarizing:
            return
        segments = self.slow.drain()
        if not segments:
            return
        self._summarizing = True
        try:
            summary = await asyncio.to_thread(self.summarizer.summarize, segments)
            self.bus.publish(
                {
                    "type": "summary",
                    "session_id": self.session.session_id,
                    "summary_id": uuid.uuid4().hex,
                    **summary.event_fields(),
                    "stats": self.session.stats(),
                }
            )
        finally:
            self._summarizing = False

    async def _timer_loop(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            for text in self.segmenter.flush_expired():
                self._decision_queue.put_nowait((text, list(self._pending_source_ids)))
            if not self.segmenter.pending:
                self._pending_source_ids.clear()
            if self.slow.due():
                await self._summarize()

    def set_strength(self, strength: int) -> dict:
        self.policy.set_strength(strength)
        return {"type": "strength", "strength": strength, "effective": self.policy.effective()}

    def state(self) -> dict:
        return {
            "session_id": self.session.session_id,
            "topics": self.tracker.topics,
            "current_topic": self.tracker.current,
            "strength": self.policy.strength,
            "effective": self.policy.effective(),
            "stats": self.session.stats(),
            "summary_ready": self.summarizer is not None,
        }

    def sources(self, session_id: str, seqs: list[int]) -> list[dict] | None:
        if session_id != self.session.session_id:
            return None
        records = {record.seq: record for record in self.session.segments}
        if any(seq not in records for seq in seqs):
            return None
        return [
            {
                "seq": records[seq].seq,
                "text": records[seq].text,
                "created_at": records[seq].created_at,
            }
            for seq in seqs
        ]

    def add_topic(self, name: str, description: str) -> dict:
        self.tracker.add_topic(name, description)
        return {"type": "topics", "topics": self.tracker.topics}
