import asyncio
import logging
import time
import uuid

from stream_filter.decision.cascade_router import CascadeRouter
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.filter.buffers import FastBuffer, KeptSegment, SlowBuffer
from stream_filter.filter.threshold_policy import ThresholdPolicy
from stream_filter.llm.summarizer import Summarizer
from stream_filter.segmenter.buffer_manager import BufferManager
from stream_filter.state.session import SessionState
from stream_filter.state.topic_tracker import TopicTracker


class EventBus:
    """进程内事件总线：UI WebSocket 与桌宠 SSE 各自订阅，事件快照不积压。"""

    def __init__(self, history: int = 500):
        self._subscribers: set[asyncio.Queue] = set()
        self._history: list[dict] = []
        self._history_max = history

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        for event in self._history:
            queue.put_nowait(event)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    def publish(self, event: dict) -> None:
        self._history.append(event)
        if len(self._history) > self._history_max:
            self._history = self._history[-self._history_max :]
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # 订阅方消费不动时丢最旧事件，保住实时性
                _ = queue.get_nowait()
                queue.put_nowait(event)


class FilterPipeline:
    """全链路编排：ASR 事件进，UI/桌宠事件出。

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
        self.router = CascadeRouter(engine, thresholds)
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
        self._last_pet_state = ""
        self._timer_task: asyncio.Task | None = None
        # 决策与 ASR 摄入解耦：推理耗时不阻塞转写流，避免长尾静默误触分片器超时
        self._decision_queue: asyncio.Queue[str] = asyncio.Queue()
        self._worker_task: asyncio.Task | None = None

    def start(self) -> None:
        self._worker_task = asyncio.create_task(self._decision_worker())
        self._timer_task = asyncio.create_task(self._timer_loop())

    async def stop(self) -> None:
        for task in (self._timer_task, self._worker_task):
            if task:
                task.cancel()
        await asyncio.gather(self._timer_task, self._worker_task, return_exceptions=True)

    async def _decision_worker(self) -> None:
        while True:
            text = await self._decision_queue.get()
            try:
                await self._decide(text)
            except Exception as exc:
                # 单段失败不能杀死 worker——那会让 drain() 永久挂起、整场会话停摆。
                # 错误显式广播给 UI，推理侧的栈走日志。
                logging.exception("片段决策失败：%s", text[:50])
                self.bus.publish({"type": "decision_error", "text": text, "error": str(exc)})
            finally:
                self._decision_queue.task_done()

    async def drain(self) -> None:
        """等决策队列清空。文件转写收尾时调用，保证统计完整。"""
        await self._decision_queue.join()

    async def push_asr_event(self, event) -> None:
        if event.kind == "partial":
            self.bus.publish({"type": "partial", "text": event.text})
            self._pet_state("listening")
            return
        for text in self.segmenter.feed(event.text):
            self._decision_queue.put_nowait(text)

    async def _decide(self, text: str) -> None:
        self._pet_state("filtering")
        effective = self.policy.effective()
        decision = await asyncio.to_thread(self.router.decide, text, self.tracker.topics, effective)
        now = time.time()
        record = self.session.record(text, decision, now)
        switch = self.tracker.observe(decision.topic)
        self.bus.publish(
            {
                "type": "decision",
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
            }
        )
        if switch:
            self.bus.publish({"type": switch.pop("event"), **switch})

        if decision.label == "filtered":
            self._pet_state("noise")
        elif decision.label == "high_value":
            self._pet_state("detected")
        else:
            self._pet_state("listening")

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
        segments = self.slow.drain()
        if not segments or not self.summarizer or self._summarizing:
            return
        self._summarizing = True
        try:
            summary = await asyncio.to_thread(self.summarizer.summarize, segments)
            self.bus.publish(
                {
                    "type": "summary",
                    "summary": summary,
                    "covered": [s.seq for s in segments],
                    "stats": self.session.stats(),
                }
            )
        except Exception as exc:
            self.bus.publish({"type": "summary_error", "error": str(exc)})
        finally:
            self._summarizing = False

    async def _timer_loop(self) -> None:
        idle_back = self.config.get("pet", {}).get("idle_back_s", 20)
        while True:
            await asyncio.sleep(0.25)
            for text in self.segmenter.flush_expired():
                self._decision_queue.put_nowait(text)
            if self.slow.due():
                await self._summarize()
            quiet = time.time() - max(self.session.last_decision_at, self.session.started_at)
            if quiet >= idle_back and self._last_pet_state not in ("", "idle"):
                self._pet_state("idle")

    def _pet_state(self, state: str) -> None:
        if state != self._last_pet_state:
            self._last_pet_state = state
            self.bus.publish({"type": "pet_state", "state": state})

    def set_strength(self, strength: int) -> dict:
        self.policy.set_strength(strength)
        return {"type": "strength", "strength": strength, "effective": self.policy.effective()}

    def add_topic(self, name: str, description: str) -> dict:
        self.tracker.add_topic(name, description)
        return {"type": "topics", "topics": self.tracker.topics}
