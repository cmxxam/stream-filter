import asyncio
import copy
import uuid

from stream_filter.asr.recheck import meeting_recognition_context
from stream_filter.llm.audio_context import candidate_context_sources
from stream_filter.server.meetings import MeetingError
from stream_filter.server.quality import CandidateReviewError


class ArchivedAudioRechecker:
    def __init__(self, meetings, rechecker, lock, recording_root, reviewer=None):
        self.meetings = meetings
        self.rechecker = rechecker
        self.lock = lock
        self.recording_root = recording_root
        self.reviewer = reviewer

    async def valid(self, job):
        detail = await asyncio.to_thread(self.meetings.get, job["meeting_id"], None)
        return job["archive_fingerprint"] == self.meetings.recheck_fingerprint(
            detail, job["source_ids"]
        )

    def _audio(self, detail, rows, password):
        row = rows[0]
        if any(
            item.get("deleted") or item.get("start") is None or item.get("end") is None
            for item in rows
        ):
            raise MeetingError("原句没有有效的录音时间范围")
        if any(
            item.get("audio_ref") != row.get("audio_ref")
            or item["start"] != row["start"]
            or item["end"] != row["end"]
            for item in rows
        ):
            raise MeetingError("合并复识别的原句必须对应同一录音范围")
        ref = row.get("audio_ref")
        source = next(
            (
                item
                for item in detail["meta"].get("audio_sources", [])
                if ref and item["id"] == ref["id"]
            ),
            None,
        )
        if source:
            if source["offset"] != ref["offset"] or source["kind"] != ref["kind"]:
                raise MeetingError("原句与归档录音的来源关联不一致")
            return (
                self.meetings.audio_path(detail["id"], source["name"], password),
                source["name"],
                source["offset"],
                False,
            )
        if ref:
            if ref["kind"] != "pcm":
                raise MeetingError("源录音尚未完成归档，无法恢复对应音频")
            uuid.UUID(ref["id"])
            directory = self.recording_root / ref["id"]
            path = directory / "audio.pcm"
            if directory.is_symlink() or path.is_symlink() or not path.is_file():
                raise MeetingError("原录音日志不存在，请在历史记录中确认音频")
            return path, None, ref["offset"], True
        if len(detail["meta"]["audio"]) != 1:
            raise MeetingError("旧多段录音没有来源关联，不能猜测对应音频")
        name = detail["meta"]["audio"][0]
        return self.meetings.audio_path(detail["id"], name, password), name, 0, False

    async def compare(self, meeting_id, source_ids, password=None, *, job=None):
        if self.lock.locked():
            raise MeetingError("已有语段正在复识别，请等待完成")
        detail = await asyncio.to_thread(self.meetings.get, meeting_id, password)
        by_id = {row["source_id"]: row for row in detail["sentences"]}
        if any(index not in by_id for index in source_ids):
            raise MeetingError("复查原句已经不存在")
        rows = [by_id[index] for index in source_ids]
        fingerprint = self.meetings.recheck_fingerprint(detail, source_ids)
        if job is not None and fingerprint != job["archive_fingerprint"]:
            raise MeetingError("原会议内容或背景已修改，停止旧任务")
        context = (
            copy.deepcopy(job["context_snapshot"])
            if job
            else meeting_recognition_context(detail, detail["confirmed_terms"])
        )
        path, name, offset, raw_pcm = await asyncio.to_thread(self._audio, detail, rows, password)
        cached = [
            report
            for report in detail["audio_rechecks"]
            if job
            and report.get("queue_job_id") == job["id"]
            and report.get("archive_fingerprint") == fingerprint
            and report["source_revision"] == by_id[report["source_id"]].get("revision", 0)
        ]
        if self.lock.locked():
            raise MeetingError("已有语段正在复识别，请等待完成")
        async with self.lock:
            if cached:
                comparison = cached[0]
            else:
                work = asyncio.create_task(
                    asyncio.to_thread(
                        self.rechecker.compare,
                        path,
                        rows[0]["start"] - offset,
                        rows[0]["end"] - offset,
                        context,
                        raw_pcm=raw_pcm,
                    )
                )
                try:
                    comparison = await asyncio.shield(work)
                finally:
                    await work
            results = []
            for row in rows:
                existing = next(
                    (report for report in cached if report["source_id"] == row["source_id"]), None
                )
                result = copy.deepcopy(existing or comparison)
                if existing is None:
                    result.update(
                        id=uuid.uuid4().hex[:12],
                        comparison_id=comparison.get("comparison_id", comparison["id"]),
                        source_id=row["source_id"],
                        source_revision=row.get("revision", 0),
                        original=row["text"],
                        current=row.get("revised")
                        if row.get("revised") is not None
                        else row["text"],
                        audio_name=name,
                        audio_ref=row.get("audio_ref"),
                        context=context,
                        meeting_id=meeting_id,
                        automatic=job is not None,
                        restored=job is not None,
                        archive_fingerprint=fingerprint,
                        group_source_ids=source_ids,
                        queue_job_id=job["id"] if job else None,
                    )
                    result["candidate_review_state"] = "pending"
                    result["context_sources"] = candidate_context_sources(rows, detail["sentences"])
                    await asyncio.to_thread(
                        self.meetings.save_audio_recheck, meeting_id, result, password
                    )
                results.append(result)
            if cached and all(
                result.get("candidate_review_state") in {"completed", "disabled"}
                or result.get("candidate_review")
                for result in results
            ):
                return results
            try:
                recommendations = (
                    await self.reviewer.review_audio_candidates(
                        comparison, rows, detail["sentences"], context
                    )
                    if self.reviewer is not None
                    else {}
                )
            except CandidateReviewError as error:
                for result in results:
                    result.update(candidate_review_state="error", candidate_review_error=str(error))
                    await asyncio.to_thread(
                        self.meetings.save_audio_recheck, meeting_id, result, password
                    )
                raise CandidateReviewError(str(error), results) from error
            for result in results:
                result.pop("candidate_review_error", None)
                result["candidate_review_state"] = "completed" if recommendations else "disabled"
                if result["source_id"] in recommendations:
                    result["candidate_review"] = recommendations[result["source_id"]]
                await asyncio.to_thread(
                    self.meetings.save_audio_recheck, meeting_id, result, password
                )
            return results
