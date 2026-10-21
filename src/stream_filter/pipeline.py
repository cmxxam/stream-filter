import asyncio
import copy
import time
import uuid
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from difflib import SequenceMatcher

from stream_filter.decision.cascade_router import ACTION_INSTRUCTIONS, CascadeRouter
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.filter.buffers import FastBuffer, KeptSegment, SlowBuffer
from stream_filter.filter.threshold_policy import ThresholdPolicy
from stream_filter.llm.audio_context import candidate_context_valid
from stream_filter.llm.source_quality import combined_source_quality
from stream_filter.llm.summarizer import Summarizer
from stream_filter.llm.terminology import effective_recognition_context
from stream_filter.segmenter.buffer_manager import BufferManager
from stream_filter.state.session import SessionState
from stream_filter.state.topic_tracker import TopicTracker


@dataclass
class DecisionJob:
    text: str
    source_ids: list[int]
    context: dict
    enqueued_at: float
    spans: list[dict]


@dataclass
class PreviewJob:
    preview_id: str
    revision: int
    text: str
    context: dict
    enqueued_at: float
    event: dict
    # 双槽调度：同一发言的预览在队列中只有一个任务，新 partial 原地更新它；
    # worker 取出后 consumed=True（此后新 partial 另建任务），
    # 句子确认时未消费的任务 cancelled=True（正式判断接管，预览不再发布）
    consumed: bool = False
    cancelled: bool = False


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

    @property
    def cursor(self) -> str:
        """Read-only position for a snapshot copied on the event-loop thread."""
        return f"{self._stream_id}:{self._seq}"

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
        self._decision_queue: asyncio.Queue[DecisionJob | PreviewJob] = asyncio.Queue()
        # 当前句预览的唯一待处理任务；partial 原地更新它，确认时取消它
        self._pending_preview_job: PreviewJob | None = None
        self.current_preview: dict | None = None
        self._transcript: list[dict] = []
        # ASR 流式中间态（未确认文字）的逐轮留档，用于会议口播稿
        self.partial_log: list[dict] = []
        self._pending_source_ids: list[int] = []
        self._worker_task: asyncio.Task | None = None
        self._analysis_lock = asyncio.Lock()
        self._decision_sources: dict[int, list[int]] = {}
        self._summary_revision = 0
        self.rules: list[dict] = []
        self.context_version = 1
        self.context_history = [self.capture_context()]
        self._context_overrides: dict[int, dict] = {}
        self._pending_parts: list[dict] = []
        self._decision_spans: dict[int, list[dict]] = {}
        self._unit_records: dict[tuple, object] = {}
        self._analysis_signatures: dict[int, tuple] = {}
        self._queued_latest: dict[tuple, DecisionJob] = {}
        self._active_job: DecisionJob | None = None
        self._coalesced = 0
        self._analysis_error: str | None = None
        self._summary_task: asyncio.Task | None = None
        self.current_meeting_id: str | None = None
        self._semantic_by_source: dict[int, dict] = {}

    def capture_context(self) -> dict:
        scene = self.config["session"]
        return {
            "version": self.context_version,
            "created_at": time.time(),
            "session_id": self.session.session_id,
            "focus": scene.get("focus", ""),
            "profile": scene.get("profile", "meeting"),
            "custom_scene_id": scene.get("custom_scene_id"),
            "scene_snapshot": copy.deepcopy(scene.get("scene_snapshot")),
            "scope_explicit": bool(scene.get("focus")),
            "topics": dict(self.tracker.topics),
            "effective": dict(self.policy.effective()),
            "action_instructions": self.router.action_instructions,
            "rules": [dict(rule) for rule in self.rules],
            "recognition_context": effective_recognition_context(self.config["asr"]),
        }

    def context_changed(self) -> dict:
        self.context_version += 1
        snapshot = self.capture_context()
        self.context_history.append(snapshot)
        event = {"type": "context_version", "context": snapshot}
        self.bus.publish(event)
        return event

    def _enqueue(self, text: str, source_ids: list[int], spans: list[dict] | None = None) -> None:
        spans = spans or [
            {"source_id": index, "start": 0, "end": len(self._transcript[index - 1]["text"])}
            for index in source_ids
        ]
        job = DecisionJob(text, list(source_ids), self.capture_context(), time.monotonic(), spans)
        key = self._span_key(spans)
        if key in self._queued_latest:
            self._coalesced += 1
        self._queued_latest[key] = job
        self._decision_queue.put_nowait(job)
        self.bus.publish({"type": "analysis_backlog", **self.backlog_state()})

    @staticmethod
    def _span_key(spans: list[dict]) -> tuple:
        return tuple((span["source_id"], span["start"], span["end"]) for span in spans)

    def backlog_state(self) -> dict:
        oldest = min(
            (job.enqueued_at for job in self._queued_latest.values()), default=time.monotonic()
        )
        return {
            "pending": len(self._queued_latest),
            "processing": self._active_job is not None,
            "oldest_wait_ms": round(max(0, time.monotonic() - oldest) * 1000, 1),
            "coalesced": self._coalesced,
            "error": self._analysis_error,
        }

    async def _evaluate(self, text: str, context: dict):
        started = time.monotonic()
        decision = await asyncio.to_thread(
            self.router.decide, text, context["topics"], context["effective"], context
        )
        decision.details["inference_wall_ms"] = (time.monotonic() - started) * 1000
        return decision

    def _schedule_summary(self) -> None:
        if "rolling_summary_s" in self.config:
            return
        if self.summarizer and (self._summary_task is None or self._summary_task.done()):
            if self._summary_task is not None:
                self._summary_task.result()
            self._summary_task = asyncio.create_task(self._summarize())

    def _enqueue_segment(self, text: str) -> None:
        spans = []
        remaining = text
        while remaining:
            part = self._pending_parts[0]
            raw = self._transcript[part["source_id"] - 1]["text"]
            size = min(len(remaining), part["end"] - part["start"])
            if raw[part["start"] : part["start"] + size] != remaining[:size]:
                raise ValueError("分析片段与ASR来源不一致")
            spans.append({**part, "end": part["start"] + size})
            part["start"] += size
            remaining = remaining[size:]
            if part["start"] == part["end"]:
                self._pending_parts.pop(0)
        self._enqueue(text, list(dict.fromkeys(span["source_id"] for span in spans)), spans)

    def _render_spans(self, spans: list[dict], overrides: dict | None = None) -> str:
        parts = []
        for span in spans:
            sentence = self._transcript[span["source_id"] - 1]
            original = sentence["text"]
            revised = (overrides or {}).get(span["source_id"], self.display_text(sentence))

            def boundary(position, original=original, revised=revised):
                if position == 0:
                    return 0
                if position == len(original):
                    return len(revised)
                for tag, left, right, new_left, new_right in SequenceMatcher(
                    None, original, revised, autojunk=False
                ).get_opcodes():
                    if left <= position < right:
                        return (
                            new_left + position - left
                            if tag == "equal"
                            else new_left
                            + (position - left) * (new_right - new_left) // (right - left)
                        )
                return 0

            parts.append(revised[boundary(span["start"]) : boundary(span["end"])])
        return "".join(parts)

    def start(self) -> None:
        self._worker_task = asyncio.create_task(self._decision_worker())
        self._worker_task.add_done_callback(self._worker_finished)
        self._timer_task = asyncio.create_task(self._timer_loop())

    def _worker_finished(self, task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is not None:
            self._analysis_error = str(task.exception())
            self.bus.publish(
                {"type": "analysis_error", "error": str(task.exception()), "raw_preserved": True}
            )

    async def stop(self) -> None:
        tasks = [
            task
            for task in (self._timer_task, self._worker_task, self._summary_task)
            if task is not None
        ]
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                raise result

    async def _decision_worker(self) -> None:
        while True:
            job = await self._decision_queue.get()
            try:
                if isinstance(job, PreviewJob):
                    if job.cancelled:
                        continue
                    # 新句首次判断优先：处理预览前先消费队列中已排队的正式句
                    await self._drain_formal_jobs()
                    if job.cancelled:
                        continue
                    await self._run_preview_job(job)
                else:
                    await self._run_formal_job(job)
            finally:
                self._decision_queue.task_done()
                self._active_job = None
                self.bus.publish({"type": "analysis_backlog", **self.backlog_state()})

    async def _drain_formal_jobs(self) -> None:
        """消费队列中已排队的正式句；顺带跳过被取消或已取代的预览任务。"""
        while True:
            try:
                other = self._decision_queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            try:
                if isinstance(other, PreviewJob):
                    continue
                await self._run_formal_job(other)
            finally:
                self._decision_queue.task_done()

    async def _run_formal_job(self, job: DecisionJob) -> None:
        key = self._span_key(job.spans)
        if self._queued_latest.get(key) is not job:
            return
        self._queued_latest.pop(key)
        self._active_job = job
        self.bus.publish({"type": "analysis_backlog", **self.backlog_state()})
        await self._decide(job.text, job.source_ids, job.context, job.spans, job.enqueued_at)

    async def _run_preview_job(self, job: PreviewJob) -> None:
        # 同一发言的后续 partial 另建任务，完成结果保留对应的文字版本。
        # 持续发言时仍发布已完成分析，已确认或切换发言后停止接收旧预览。
        job.consumed = True
        if self._pending_preview_job is job:
            self._pending_preview_job = None
        decision = await self._evaluate(job.text, job.context)
        current = self.current_preview
        if (
            job.cancelled
            or job.context["version"] != self.context_version
            or current is None
            or current["preview_id"] != job.preview_id
        ):
            return
        event = {
            **job.event,
            "type": "preview_decision",
            "label": decision.label,
            "topic": decision.topic,
            "density": decision.density,
            "action_item": decision.action_item,
            "action_probability": decision.action_probability,
            "reasons": decision.reasons,
            "details": decision.details,
            "latency_ms": round(decision.latencies_ms, 1),
            "timing": {
                "kind": "preview",
                "model_ms": decision.details["inference_wall_ms"],
                "request_to_publish_ms": (time.monotonic() - job.enqueued_at) * 1000,
            },
        }
        if current["preview_revision"] == job.revision:
            self.current_preview = event
        self.partial_log.append(event)
        self.bus.publish(event)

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
            self._enqueue_segment(text)
        self._pending_source_ids.clear()
        await self.drain()

    def transcript(self) -> list[dict]:
        return self._transcript

    async def push_asr_event(self, event) -> None:
        for task in (self._worker_task, self._timer_task):
            if task is not None and task.done():
                task.result()
                raise RuntimeError("处理任务提前终止")
        if event.kind == "uncertain":
            record = {
                "kind": "uncertain",
                "text": event.text,
                "start": event.start,
                "end": event.end,
                "at": event.end,
                "recognition": event.recognition,
            }
            self.partial_log.append(record)
            self.bus.publish({"type": "asr_uncertain", **record})
            event = replace(event, kind="line", final_sentence=True)
        if event.kind == "partial":
            # 流式中间态逐轮留档：口播稿需要 ASR 原始输出，含未确认文字
            self.partial_log.append(
                {
                    "at": event.end,
                    "start": event.start,
                    "text": event.text,
                    "recognition": event.recognition,
                }
            )
            if len(self.partial_log) > 20000:
                del self.partial_log[: len(self.partial_log) - 20000]
            current = self.current_preview
            preview_id = current["preview_id"] if current else uuid.uuid4().hex
            revision = (current["preview_revision"] + 1) if current else 1
            preview = {
                "type": "partial",
                "text": event.text,
                "session_id": self.session.session_id,
                "preview_id": preview_id,
                "preview_revision": revision,
                "start": event.start,
                "end": event.end,
                "meeting_id": self.current_meeting_id,
                "recognition": event.recognition,
                "context_version": self.context_version,
            }
            self.current_preview = preview
            self.bus.publish(preview)
            if event.text.strip():
                context = self.capture_context()
                context["previous_sources"] = tuple(
                    (row["source_id"], row["revision"], self.display_text(row))
                    for row in self._transcript[-2:]
                    if row.get("meeting_id") == self.current_meeting_id and not row.get("deleted")
                )
                context["previous_context"] = "\n".join(
                    row[2] for row in context["previous_sources"]
                )[-160:]
                pending = self._pending_preview_job
                if pending is not None and not pending.consumed and not pending.cancelled:
                    # 同一发言的预览仍在队列：原地更新为最新文字，不重复入队
                    pending.revision = revision
                    pending.text = event.text
                    pending.context = context
                    pending.event = preview
                    pending.enqueued_at = time.monotonic()
                else:
                    job = PreviewJob(
                        preview_id, revision, event.text, context, time.monotonic(), preview
                    )
                    self._pending_preview_job = job
                    self._decision_queue.put_nowait(job)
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
            "revised": None,
            "revision": 0,
            "revision_history": [],
            "context_version": self.context_version,
            "confirmed_at": time.time(),
            "_confirmed_monotonic": time.monotonic(),
            "asr_batch_ms": event.asr_batch_ms,
            "recognition": event.recognition,
            "audio_ref": event.audio_ref,
            "speaker": event.speaker,
            "meeting_id": self.current_meeting_id,
            "semantic_reviews": [],
            "preview_id": self.current_preview["preview_id"] if self.current_preview else None,
        }
        pending = self._pending_preview_job
        if pending is not None and not pending.consumed:
            # 句子已确认：未消费的预览取消，正式判断接管
            pending.cancelled = True
        self._pending_preview_job = None
        self.current_preview = None
        self._transcript.append(raw)
        self.bus.publish(raw)
        if event.final_sentence:
            for text in self.segmenter.finish():
                self._enqueue_segment(text)
            self._pending_source_ids.clear()
            self._enqueue(event.text, [source_id])
        else:
            cleaned = event.text.strip().lstrip("，,、；; ")
            if cleaned:
                start = event.text.index(cleaned)
                self._pending_parts.append(
                    {"source_id": source_id, "start": start, "end": start + len(cleaned)}
                )
            self._pending_source_ids.append(source_id)
            for text in self.segmenter.feed(event.text):
                self._enqueue_segment(text)
            if not self.segmenter.pending:
                self._pending_source_ids.clear()

    async def _decide(
        self,
        text: str,
        source_ids: list[int],
        context: dict | None = None,
        spans: list[dict] | None = None,
        enqueued_at: float | None = None,
    ) -> None:
        async with self._analysis_lock:
            started = time.monotonic()
            spans = spans or [
                {"source_id": index, "start": 0, "end": len(self._transcript[index - 1]["text"])}
                for index in source_ids
            ]
            context = context or self.capture_context()
            for source_id in source_ids:
                override = self._context_overrides.get(source_id)
                if override and override["version"] > context["version"]:
                    context = override
            text = self._render_spans(spans)
            context = self._source_context(source_ids, context)
            key = self._span_key(spans)
            record = self._unit_records.get(key)
            if record is not None:
                if self._analysis_signatures[record.seq] == self._analysis_signature(text, context):
                    return
            revisions = {index: self._transcript[index - 1]["revision"] for index in source_ids}
        decision = await self._evaluate(text, context)
        async with self._analysis_lock:
            if (
                any(
                    self._transcript[index - 1]["revision"] != revision
                    for index, revision in revisions.items()
                )
                or any(
                    self._context_overrides.get(index, {}).get("version", context["version"])
                    > context["version"]
                    for index in source_ids
                )
                or self._source_context(source_ids, context)["previous_sources"]
                != context["previous_sources"]
            ):
                self._enqueue(self._render_spans(spans), source_ids, spans)
                return
            record = self._unit_records.get(key)
            if record is not None:
                review_id = record.decision.details.get("semantic_review", {}).get("batch_id")
                batch = self._semantic_by_source.get(source_ids[0])
                if (
                    batch
                    and batch["batch_id"] == review_id
                    and batch["context_version"] == context["version"]
                    and candidate_context_valid(batch, self._transcript)
                ):
                    return
                self._apply_replacements(
                    [(record, source_ids, text, decision)], context, enqueued_at or started
                )
                return
            flush = self._publish_decision(
                text, source_ids, context, spans, key, enqueued_at or started, started, decision
            )
        if flush:
            self._schedule_summary()

    def _publish_decision(
        self,
        text: str,
        source_ids: list[int],
        context: dict,
        spans: list[dict],
        key: tuple,
        enqueued_at: float,
        started: float,
        decision,
    ) -> bool:
        inferred_at = time.monotonic()
        now = time.time()
        record = self.session.record(text, decision, now)
        self._decision_sources[record.seq] = list(source_ids)
        self._decision_spans[record.seq] = spans
        self._unit_records[key] = record
        self._analysis_signatures[record.seq] = self._analysis_signature(text, context)
        switch = (
            self.tracker.observe(decision.topic)
            if context["version"] == self.context_version
            else None
        )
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
            "analysis_revision": 0,
            "context_version": context["version"],
            "source_revisions": {
                index: self._transcript[index - 1]["revision"] for index in source_ids
            },
            "start": self._transcript[source_ids[0] - 1]["start"] if source_ids else None,
            "end": self._transcript[source_ids[-1] - 1]["end"] if source_ids else None,
        }
        for source_id in source_ids:
            self._transcript[source_id - 1]["decisions"].append(event)
        published_at = time.monotonic()
        confirmed = min(self._transcript[index - 1]["_confirmed_monotonic"] for index in source_ids)
        event["timing"] = {
            "kind": "initial",
            "queue_wait_ms": round((started - enqueued_at) * 1000, 1),
            "segment_wait_ms": round((enqueued_at - confirmed) * 1000, 1),
            "model_ms": round(decision.details["inference_wall_ms"], 1),
            "publish_ms": round((published_at - inferred_at) * 1000, 1),
            "confirmation_to_publish_ms": round((published_at - confirmed) * 1000, 1),
            "asr_batch_ms": self._transcript[source_ids[-1] - 1]["asr_batch_ms"],
        }
        self.bus.publish(event)
        if switch:
            self.bus.publish({"type": switch.pop("event"), **switch})

        flush = False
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
        batches = {
            self._semantic_by_source[index]["batch_id"]: self._semantic_by_source[index]
            for index in source_ids
            if index in self._semantic_by_source
        }
        for batch in batches.values():
            self._apply_semantic_records(batch, context)
        return flush

    @staticmethod
    def display_text(sentence: dict) -> str:
        return sentence["revised"] if sentence.get("revised") is not None else sentence["text"]

    def _source_context(self, source_ids: list[int], context: dict) -> dict:
        meeting_id = self._transcript[source_ids[0] - 1].get("meeting_id")
        previous = [
            row
            for row in self._transcript
            if row["source_id"] < min(source_ids)
            and row.get("meeting_id") == meeting_id
            and not row.get("deleted")
        ][-2:]
        basis = tuple(
            (row["source_id"], row["revision"], self.display_text(row)) for row in previous
        )
        return {
            **context,
            "previous_sources": basis,
            "previous_context": "\n".join(item[2] for item in basis)[-160:],
        }

    @staticmethod
    def _analysis_signature(text: str, context: dict) -> tuple:
        return text, context["version"], context.get("previous_sources", ())

    def record_asr_verification(self, source_id: int, verification: dict) -> dict:
        sentence = self._transcript[source_id - 1]
        sentence["recognition"] = {
            **(sentence.get("recognition") or {}),
            "asr_verify": verification,
        }
        self.bus.publish(
            {
                "type": "asr_hybrid_compare",
                "session_id": self.session.session_id,
                "source_id": source_id,
                **verification,
            }
        )
        return sentence

    async def revise(self, source_id: int, text: str, expected_revision: int) -> dict:
        if not text.strip():
            raise ValueError("修订内容不能为空")
        if source_id < 1 or source_id > len(self._transcript):
            raise KeyError(source_id)
        async with self._analysis_lock:
            sentence = self._transcript[source_id - 1]
            if sentence["revision"] != expected_revision:
                raise ValueError("原句已被修改，请重新读取当前版本")
            context = self.capture_context()
            sentence["revision_history"].append(
                {
                    "revision": sentence["revision"],
                    "text": self.display_text(sentence),
                    "changed_at": time.time(),
                }
            )
            sentence["revised"] = text
            sentence["revision"] += 1
            self._context_overrides[source_id] = context
            self._summary_revision += 1
            self.bus.publish(
                {
                    "type": "transcript_revision",
                    "session_id": self.session.session_id,
                    "source_id": source_id,
                    "revised": text,
                    "revision": sentence["revision"],
                }
            )
            affected = {source_id}
            following = [
                row["source_id"]
                for row in self._transcript
                if row["source_id"] > source_id
                and row.get("meeting_id") == sentence.get("meeting_id")
                and not row.get("deleted")
            ][:2]
            affected.update(following)
            queued = self._queue_reanalysis(affected, context)
            self.bus.publish({"type": "summary_invalidated", "source_ids": [source_id]})
            return {
                "source_id": source_id,
                "revision": sentence["revision"],
                "revised": text,
                "reanalyzed": 0,
                "queued": queued,
            }

    def _queue_reanalysis(self, source_ids, context: dict) -> int:
        queued = 0
        for index in source_ids:
            self._context_overrides[index] = context
        for record in self.session.segments:
            ids = self._decision_sources[record.seq]
            if not set(ids).intersection(source_ids):
                continue
            spans = self._decision_spans[record.seq]
            text = self._render_spans(spans)
            if self._analysis_signatures[record.seq] == self._analysis_signature(
                text, self._source_context(ids, context)
            ):
                continue
            self._enqueue(text, ids, spans)
            queued += 1
        self.bus.publish(
            {"type": "analysis_pending", "source_ids": sorted(source_ids), "queued": queued}
        )
        return queued

    def _apply_replacements(self, replacements: list, context: dict, requested_at: float) -> None:
        for record, ids, revised_text, decision in replacements:
            record.text, record.decision = revised_text, decision
            self._analysis_signatures[record.seq] = self._analysis_signature(
                revised_text, self._source_context(ids, context)
            )
            previous = next(
                event
                for event in reversed(self._transcript[ids[0] - 1]["decisions"])
                if event["seq"] == record.seq
            )
            event = {
                **previous,
                "type": "decision",
                "text": revised_text,
                "label": decision.label,
                "topic": decision.topic,
                "density": decision.density,
                "action_item": decision.action_item,
                "action_probability": decision.action_probability,
                "reasons": decision.reasons,
                "details": decision.details,
                "latency_ms": round(decision.latencies_ms, 1),
                "reanalysis": True,
                "analysis_revision": previous.get("analysis_revision", 0) + 1,
                "context_version": context["version"],
                "source_revisions": {
                    index: self._transcript[index - 1]["revision"] for index in ids
                },
                "timing": {
                    "kind": "revision",
                    "model_ms": round(decision.details["inference_wall_ms"], 1),
                    "request_to_publish_ms": round((time.monotonic() - requested_at) * 1000, 1),
                },
            }
            if decision.details.get("semantic_review"):
                event["timing"] = {
                    "kind": "semantic_review",
                    "model_ms": decision.details["semantic_review"]["api_latency_ms"],
                    "request_to_publish_ms": round((time.monotonic() - requested_at) * 1000, 1),
                }
            for index in ids:
                self._transcript[index - 1]["decisions"].append(event)
            kept = (
                None
                if decision.label == "filtered"
                else KeptSegment(
                    revised_text,
                    decision.topic,
                    decision.label,
                    decision.action_item,
                    record.seq,
                    decision.density,
                )
            )
            self.fast.replace(record.seq, kept)
            self.slow.replace(record.seq, kept)
            self.bus.publish(event)
        self.session.refresh()

    async def apply_semantic_review(self, batch: dict, context: dict) -> int:
        async with self._analysis_lock:
            if (
                context["version"] != self.context_version
                or any(
                    self._transcript[index - 1]["revision"] != revision
                    for index, revision in batch["source_revisions"].items()
                )
                or not candidate_context_valid(batch, self._transcript)
            ):
                return 0
            for index in batch["source_revisions"]:
                self._transcript[index - 1]["semantic_reviews"].append(copy.deepcopy(batch))
                self._semantic_by_source[index] = batch
                self._context_overrides[index] = context
            return self._apply_semantic_records(batch, context)

    def _apply_semantic_records(self, batch: dict, context: dict) -> int:
        if context["version"] != batch["context_version"] or not candidate_context_valid(
            batch, self._transcript
        ):
            return 0
        replacements = []
        for record in self.session.segments:
            ids = self._decision_sources[record.seq]
            if any(
                index not in batch["source_revisions"]
                or self._transcript[index - 1]["revision"] != batch["source_revisions"][index]
                for index in ids
            ):
                continue
            if (
                record.decision.details.get("semantic_review", {}).get("batch_id")
                == batch["batch_id"]
            ):
                continue
            assessment = next(
                (item for item in batch["assessments"] if set(ids).issubset(item["source_ids"])),
                None,
            )
            if assessment is None:
                continue
            unrelated = assessment["relevance"] == "unrelated" and context["scope_explicit"]
            uncertain = assessment["relevance"] == "uncertain"
            text_quality = combined_source_quality(
                [self._transcript[index - 1] for index in ids],
                sentences=self._transcript,
                context=context,
            )
            text_uncertain = text_quality["verdict"] in {"unchecked", "suspect", "incomplete"}
            action = (
                assessment["action_item"] and not unrelated and not uncertain and not text_uncertain
            )
            label = (
                "filtered"
                if unrelated
                else "high_value"
                if action
                or (
                    not uncertain
                    and not text_uncertain
                    and assessment["value"] >= context["effective"]["high_value"]
                )
                else "normal"
            )
            details = copy.deepcopy(record.decision.details)
            details["laya_result"] = details.get("laya_result") or asdict(record.decision)
            details["semantic_review"] = {
                **assessment,
                "batch_id": batch["batch_id"],
                "model": batch["model"],
                "context_version": batch["context_version"],
                "api_latency_ms": batch["api_latency_ms"],
            }
            details["review_required"] = uncertain or text_uncertain
            details["text_quality"] = text_quality
            details["program_policy"] = {
                "source": "semantic_review",
                "label": label,
                "action_item": action,
                "scope_explicit": context["scope_explicit"],
                "thresholds": context["effective"],
            }
            decision = replace(
                record.decision,
                label=label,
                topic=assessment["topic"],
                density=assessment["value"],
                action_item=action,
                reasons=["语段复核：" + assessment["reason"]],
                details=details,
            )
            replacements.append(
                (record, ids, self._render_spans(self._decision_spans[record.seq]), decision)
            )
        if replacements:
            self._apply_replacements(replacements, context, batch["request_started_monotonic"])
            self._summary_revision += 1
            self.bus.publish(
                {"type": "summary_invalidated", "source_ids": list(batch["source_revisions"])}
            )
        return len(replacements)

    async def reanalyse(self, source_ids: list[int], expected_version: int) -> dict:
        if any(index < 1 or index > len(self._transcript) for index in source_ids):
            raise KeyError("原句不存在")
        async with self._analysis_lock:
            if self.context_version != expected_version:
                raise ValueError("关注内容已变化，请确认当前版本后重判")
            context = self.capture_context()
            queued = self._queue_reanalysis(source_ids, context)
            self._summary_revision += 1
            self.bus.publish({"type": "summary_invalidated", "source_ids": source_ids})
            return {"reanalyzed": 0, "queued": queued, "context_version": context["version"]}

    async def _summarize(self) -> None:
        if not self.summarizer or self._summarizing:
            return
        segments = self.slow.drain()
        if self.config.get("quality", {}).get("enabled", False):
            checked = []
            for segment in segments:
                ids = self._decision_sources[segment.seq]
                segment.quality = combined_source_quality(
                    [self._transcript[index - 1] for index in ids],
                    sentences=self._transcript,
                    context=self.capture_context(),
                )
                if segment.quality["verdict"] == "unchecked":
                    self.slow.push(segment)
                elif segment.quality["verdict"] in {"clear", "manual"}:
                    checked.append(segment)
            segments = checked
        if not segments:
            return
        self._summarizing = True
        revision = self._summary_revision
        try:
            summary = await asyncio.to_thread(self.summarizer.summarize, segments)
            if revision != self._summary_revision:
                records = {record.seq: record for record in self.session.segments}
                for segment in segments:
                    record = records[segment.seq]
                    decision = record.decision
                    current = (
                        None
                        if decision.label == "filtered"
                        else KeptSegment(
                            record.text,
                            decision.topic,
                            decision.label,
                            decision.action_item,
                            record.seq,
                            decision.density,
                        )
                    )
                    self.slow.replace(record.seq, current)
                self.bus.publish({"type": "summary_invalidated", "source_ids": []})
                return
            self.bus.publish(
                {
                    "type": "summary",
                    "session_id": self.session.session_id,
                    "summary_id": uuid.uuid4().hex,
                    **summary.event_fields(),
                    "stats": self.session.stats(),
                }
            )
        except Exception as error:  # noqa: BLE001 - 摘要服务不可用不终止会话，失败可见可恢复
            self.bus.publish({"type": "summary_error", "error": str(error)})
        finally:
            self._summarizing = False

    async def _timer_loop(self) -> None:
        last_backlog = time.monotonic()
        while True:
            await asyncio.sleep(0.25)
            for text in self.segmenter.flush_expired():
                self._enqueue_segment(text)
            if not self.segmenter.pending:
                self._pending_source_ids.clear()
            if self.slow.due():
                self._schedule_summary()
            if (self._queued_latest or self._active_job) and time.monotonic() - last_backlog >= 1:
                self.bus.publish({"type": "analysis_backlog", **self.backlog_state()})
                last_backlog = time.monotonic()

    def set_strength(self, strength: int) -> dict:
        self.policy.set_strength(strength)
        self.context_changed()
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
            "profile": self.config["session"].get("profile", "meeting"),
            "custom_scene_id": self.config["session"].get("custom_scene_id"),
            "scene_snapshot": copy.deepcopy(self.config["session"].get("scene_snapshot")),
            "context_version": self.context_version,
            "context_history": self.context_history,
            "rules": self.rules,
            "analysis_backlog": self.backlog_state(),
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
        topics = {**self.tracker.topics, name: description}
        self.router.validate_context(topics, {**self.capture_context(), "topics": topics})
        self.tracker.add_topic(name, description)
        self.context_changed()
        return {"type": "topics", "topics": self.tracker.topics}
