import asyncio
import copy
import time
import uuid


class RecheckDeferred(RuntimeError):
    pass


class AutomaticRecheckQueue:
    def __init__(
        self, *, snapshot, blocked, compare, changed, enabled=True, restore=None, validate=None
    ):
        self.snapshot = snapshot
        self.blocked = blocked
        self.compare = compare
        self.changed = changed
        self.restore = restore
        self.validate = validate
        self.enabled = enabled
        self.jobs = []
        self._task = None
        self._current = None
        self._idle = asyncio.Event()
        self._idle.set()
        self._next_at = 0.0
        self.error = None
        self.recovering = False
        self.skipped_locked = 0
        self.recovery_errors = []
        self._settings_revision = 0

    def state(self):
        return {
            "enabled": self.enabled,
            "error": self.error,
            "recovering": self.recovering,
            "skipped_locked": self.skipped_locked,
            "recovery_errors": copy.deepcopy(self.recovery_errors),
            "jobs": copy.deepcopy(self.jobs),
        }

    def start(self):
        self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass

    async def wait_current(self):
        await self._idle.wait()

    async def set_enabled(self, enabled):
        self.enabled = enabled
        self._settings_revision += 1
        await self.changed(None, self.state())

    async def recover(self):
        if self.restore is None:
            return
        if self.recovering:
            raise RuntimeError("正在恢复复查记录，请等待完成")
        self.recovering = True
        await self.changed(None, self.state())
        try:
            restored = await self.restore()
            if self._settings_revision == 0:
                self.enabled = restored["enabled"]
            self.skipped_locked = restored["skipped_locked"]
            self.recovery_errors = restored["recovery_errors"]
            known = {job["id"] for job in self.jobs}
            for job in restored["jobs"]:
                if job["id"] in known:
                    continue
                job["key"] = (
                    job["session_id"],
                    job["meeting_id"],
                    job["context_version"],
                    self._range(
                        {"audio_ref": job["audio_ref"], "start": job["start"], "end": job["end"]}
                    ),
                )
                if (
                    job["state"] in {"queued", "waiting"}
                    and sum(item["state"] in {"queued", "waiting", "running"} for item in self.jobs)
                    >= 40
                ):
                    job.update(
                        state="error", message="待复查范围超过40段，请从对应历史原句手动复识别"
                    )
                self.jobs.append(job)
                known.add(job["id"])
                await self.changed(job, self.state())
        finally:
            self.recovering = False
            await self.changed(None, self.state())

    @staticmethod
    def _range(row):
        ref = row.get("audio_ref")
        if not ref or row.get("start") is None or row.get("end") is None:
            return None
        return (ref["kind"], ref["id"], ref["offset"], row["start"], row["end"])

    async def enqueue(self, batch):
        if not self.enabled:
            return
        scene, rows = self.snapshot()
        if scene["version"] != batch["context_version"]:
            return
        versions = {int(key): value for key, value in batch["source_revisions"].items()}
        by_id = {row["source_id"]: row for row in rows}
        if any(
            index not in by_id or by_id[index]["revision"] != revision
            for index, revision in versions.items()
        ):
            return
        for note in batch["annotations"]:
            row = by_id.get(note["source_id"])
            if (
                row is None
                or row.get("deleted")
                or row.get("meeting_id") != scene["meeting_id"]
                or note["source_id"] not in versions
                or note["status"] not in {"inferred", "unsure"}
            ):
                continue
            span = self._range(row)
            if span is None or note["original"] not in (
                row.get("revised") if row.get("revised") is not None else row["text"]
            ):
                continue
            identity = (scene["session_id"], row.get("meeting_id"), scene["version"], span)
            existing = next((job for job in self.jobs if job["key"] == identity), None)
            if existing:
                if note not in existing["annotations"]:
                    existing["annotations"].append(copy.deepcopy(note))
                    await self.changed(existing, self.state())
                continue
            targets = [
                item
                for item in rows
                if not item.get("deleted")
                and item.get("meeting_id") == row.get("meeting_id")
                and self._range(item) == span
            ]
            job = {
                "id": uuid.uuid4().hex[:12],
                "key": identity,
                "session_id": scene["session_id"],
                "meeting_id": row.get("meeting_id"),
                "context_version": scene["version"],
                "context_snapshot": copy.deepcopy(scene["recognition_context"]),
                "source_revisions": {item["source_id"]: item["revision"] for item in targets},
                "source_ids": [item["source_id"] for item in targets],
                "audio_ref": row["audio_ref"],
                "start": row["start"],
                "end": row["end"],
                "annotations": [copy.deepcopy(note)],
                "created_at": time.time(),
                "state": "queued",
                "message": "等待本地录音复识别",
                "results": [],
            }
            if sum(item["state"] in {"queued", "waiting", "running"} for item in self.jobs) >= 40:
                job.update(state="error", message="待复查范围超过40段，请从对应原句手动复识别")
            self.jobs.append(job)
            await self.changed(job, self.state())

    def _valid(self, job):
        scene, rows = self.snapshot()
        if (
            scene["session_id"] != job["session_id"]
            or scene["version"] != job["context_version"]
            or scene["meeting_id"] != job["meeting_id"]
        ):
            return False
        sources = {row["source_id"]: row for row in rows}
        return all(
            index in sources
            and not sources[index].get("deleted")
            and sources[index]["revision"] == revision
            and sources[index].get("meeting_id") == job["meeting_id"]
            for index, revision in job["source_revisions"].items()
        )

    async def _job_valid(self, job):
        return await self.validate(job) if job.get("restored") else self._valid(job)

    async def _run(self):
        try:
            await self.recover()
            await self._loop()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.error = str(error)
            await self.changed(None, self.state())
            raise
        finally:
            for job in self.jobs:
                if job["state"] not in {"queued", "waiting"}:
                    continue
                if not job.get("restored") and not self._valid(job):
                    job.update(state="stale", message="场景或原句已修改，旧任务不再恢复")
                else:
                    job.update(state="waiting", message="软件已退出，下次启动恢复未完成复查")
                await self.changed(job, self.state())

    async def _loop(self):
        while True:
            await asyncio.sleep(1)
            pending = [job for job in self.jobs if job["state"] in {"queued", "waiting"}]
            for job in pending:
                if not job.get("restored") and not self._valid(job):
                    job.update(state="stale", message="场景或原句已修改，本次复查已取消")
                    await self.changed(job, self.state())
            pending = [job for job in pending if job["state"] in {"queued", "waiting"}]
            if not pending:
                continue
            reason = self.blocked() if self.enabled else "自动复识别已暂停"
            if not reason and time.monotonic() < self._next_at:
                reason = "等待上一段复识别后的15秒间隔"
            if reason:
                for job in pending:
                    if job["state"] != "waiting" or job["message"] != reason:
                        job.update(state="waiting", message=reason)
                        await self.changed(job, self.state())
                continue
            job = pending[0]
            job.update(state="running", message="正在本机读取录音并复识别")
            self._idle.clear()
            try:
                if not await self._job_valid(job):
                    job.update(state="stale", message="原会议内容或背景已修改，旧任务不再执行")
                else:
                    await self.changed(job, self.state())
                    if job["state"] != "error":
                        self._current = asyncio.create_task(self.compare(job))
                        results = await asyncio.shield(self._current)
                        if await self._job_valid(job):
                            job.update(
                                state="completed",
                                message="录音复识别完成，请选择对应句子核对",
                                results=results,
                            )
                        else:
                            job.update(
                                state="stale", message="复识别期间场景或原句变化，结果未采纳"
                            )
            except asyncio.CancelledError:
                if self._current is not None:
                    results = await self._current
                    job.update(
                        state="completed",
                        message="软件退出前已完成比较，结果已保存",
                        results=results,
                    )
                else:
                    job.update(state="waiting", message="软件退出，下次启动恢复未完成复查")
                await self.changed(job, self.state())
                raise
            except RecheckDeferred as error:
                job.update(state="waiting", message=str(error))
            except Exception as error:  # noqa: BLE001 - 任务边界公开错误，保留原稿，不自动重试
                if job.get("restored") or self._valid(job):
                    job.update(state="error", message=str(getattr(error, "detail", error)))
                else:
                    job.update(state="stale", message="场景或原句已修改，本次复查已取消")
            finally:
                self._current = None
                self._next_at = time.monotonic() + 15
                self._idle.set()
            await self.changed(job, self.state())
