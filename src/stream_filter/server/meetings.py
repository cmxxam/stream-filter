import copy
import hashlib
import json
import os
import re
import secrets
import shutil
import wave
from datetime import datetime
from functools import wraps
from pathlib import Path
from threading import RLock

from stream_filter.llm.audio_context import candidate_context_valid
from stream_filter.llm.meeting_map import source_fingerprint
from stream_filter.llm.source_quality import source_quality
from stream_filter.llm.terminology import ConfirmedTerm, confirmed_terms, source_reading

DEFAULT_TOPIC = "未分类"
SAFE_NAME = re.compile(r"[^\w\u4e00-\u9fff .()-]+")
LOCK_FILE = ".lock.json"


def sanitize(name: str, fallback: str) -> str:
    cleaned = SAFE_NAME.sub(" ", name).strip().replace("/", " ").replace(":", "：")
    return cleaned[:60] or fallback


class MeetingError(Exception):
    """会议库操作失败；message 直接作为接口 detail。"""


def synchronized(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return call


class MeetingStore:
    """会议记录库：主题文件夹 → 会议文件夹，全部内容落在真实目录与文件里。

    目录结构（默认 ~/Documents/Stream Filter/Meetings/）：
      <主题>/<YYYY-MM-DD HH-MM-SS 会议名>/
        meeting.json     元信息；transcript.json 逐句原稿+Laya评判+校对注；
        summary.md       会议总结（可人工编辑）；audio/ 原始音频；
        .lock.json       存在即上锁，查看与修改都要求密码
    """

    def __init__(self, root: Path):
        self.root = root
        self._lock = RLock()
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------- 查找与校验 ----------

    def _meeting_dir(self, meeting_id: str) -> Path:
        if "/" in meeting_id or meeting_id in {"", ".", ".."}:
            raise MeetingError("会议标识无效")
        for topic_dir in sorted(self.root.iterdir()):
            if not topic_dir.is_dir() or topic_dir.is_symlink() or topic_dir.name.startswith("."):
                continue
            candidate = topic_dir / meeting_id
            if candidate.is_dir() and not candidate.is_symlink():
                return candidate
        raise MeetingError("会议不存在")

    def _read_meta(self, meeting_dir: Path) -> dict:
        meta_file = meeting_dir / "meeting.json"
        if not meta_file.is_file():
            raise MeetingError("会议缺少元信息文件")
        return json.loads(meta_file.read_text(encoding="utf-8"))

    def _write_meta(self, meeting_dir: Path, meta: dict) -> None:
        self._write_json(meeting_dir / "meeting.json", meta)

    @staticmethod
    def _write_json(path: Path, value) -> None:
        pending = path.with_suffix(path.suffix + ".next")
        with pending.open("w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        pending.replace(path)

    def _locked(self, meeting_dir: Path) -> bool:
        return (meeting_dir / LOCK_FILE).is_file()

    def _check_password(self, meeting_dir: Path, password: str | None) -> None:
        if meeting_dir.parent != self.root:
            self._check_password(meeting_dir.parent, password)
        if not self._locked(meeting_dir):
            return
        if not password:
            raise MeetingError("此会议已上锁，需要密码")
        record = json.loads((meeting_dir / LOCK_FILE).read_text(encoding="utf-8"))
        digest = hashlib.sha256((record["salt"] + password).encode()).hexdigest()
        if not secrets.compare_digest(digest, record["hash"]):
            raise MeetingError("会议密码不正确")

    def _topic_dir(self, name: str) -> Path:
        if name != sanitize(name, DEFAULT_TOPIC):
            raise MeetingError("主题名称无效")
        directory = self.root / name
        if not directory.is_dir() or directory.is_symlink():
            raise MeetingError("主题不存在")
        return directory

    def lock_topic(self, name: str, password: str) -> dict:
        directory = self._topic_dir(name)
        if self._locked(directory):
            raise MeetingError("主题已上锁")
        if any(child.is_dir() and self._locked(child) for child in directory.iterdir()):
            raise MeetingError("请先解除下属会议的独立锁，再设置主题密码")
        salt = secrets.token_hex(16)
        digest = hashlib.sha256((salt + password).encode()).hexdigest()
        (directory / LOCK_FILE).write_text(json.dumps({"salt": salt, "hash": digest}))
        return {"locked": True}

    def unlock_topic(self, name: str, password: str) -> dict:
        directory = self._topic_dir(name)
        self._check_password(directory, password)
        (directory / LOCK_FILE).unlink()
        return {"locked": False}

    def audio_path(self, meeting_id: str, name: str, password: str | None) -> Path:
        directory = self._meeting_dir(meeting_id)
        self._check_password(directory, password)
        if Path(name).name != name:
            raise MeetingError("音频名称无效")
        path = directory / "audio" / name
        if not path.is_file() or path.is_symlink():
            raise MeetingError("音频不存在")
        return path

    # ---------- 目录浏览 ----------

    def topics(self, *, passwords: dict[str, str] | None = None) -> list[dict]:
        result = []
        for topic_dir in sorted(self.root.iterdir()):
            if not topic_dir.is_dir() or topic_dir.is_symlink() or topic_dir.name.startswith("."):
                continue
            meetings = []
            for meeting_dir in sorted(topic_dir.iterdir(), reverse=True):
                if (
                    not meeting_dir.is_dir()
                    or meeting_dir.is_symlink()
                    or meeting_dir.name.startswith(".")
                ):
                    continue
                meta = self._read_meta(meeting_dir)
                meetings.append(
                    {
                        "id": meeting_dir.name,
                        "name": meta.get("name", meeting_dir.name),
                        "started_at": meta.get("started_at"),
                        "ended_at": meta.get("ended_at"),
                        "duration_s": meta.get("duration_s"),
                        "locked": self._locked(meeting_dir),
                        "has_summary": (meeting_dir / "summary.md").is_file(),
                        "sentence_count": meta.get("sentence_count", 0),
                    }
                )
            locked = self._locked(topic_dir)
            granted = locked and passwords is not None and topic_dir.name in passwords
            if granted:
                self._check_password(topic_dir, passwords[topic_dir.name])
            result.append(
                {
                    "name": topic_dir.name,
                    "locked": locked,
                    "meetings": [] if locked and not granted else meetings,
                }
            )
        return result

    @synchronized
    def read_topic(self, name: str, password: str | None) -> dict:
        directory = self._topic_dir(name)
        self._check_password(directory, password)
        return next(
            item for item in self.topics(passwords={name: password or ""}) if item["name"] == name
        )

    def create_topic(self, name: str) -> dict:
        topic = sanitize(name, DEFAULT_TOPIC)
        directory = self.root / topic
        if directory.exists():
            raise MeetingError("同名主题已存在")
        directory.mkdir()
        return {"name": topic}

    def rename_topic(self, name: str, new_name: str) -> dict:
        directory = self._topic_dir(name)
        if self._locked(directory):
            raise MeetingError("请先解锁文件夹再重命名")
        target_name = sanitize(new_name, DEFAULT_TOPIC)
        destination = self.root / target_name
        if destination.exists():
            raise MeetingError("同名文件夹已存在")
        directory.rename(destination)
        for meeting in destination.iterdir():
            if (
                meeting.is_dir()
                and not meeting.is_symlink()
                and (meeting / "meeting.json").is_file()
            ):
                meta = self._read_meta(meeting)
                meta["topic"] = target_name
                self._write_meta(meeting, meta)
        return {"name": target_name}

    # ---------- 会议写入 ----------

    def create_meeting(self, topic: str | None, name: str) -> dict:
        topic_name = sanitize(topic or DEFAULT_TOPIC, DEFAULT_TOPIC)
        (self.root / topic_name).mkdir(exist_ok=True)
        if self._locked(self.root / topic_name):
            raise MeetingError("目标文件夹已锁定，请先解锁")
        started = datetime.now()
        directory_name = (
            started.strftime("%Y-%m-%d %H-%M-%S ")
            + sanitize(name, "会议")
            + " "
            + secrets.token_hex(4)
        )
        meeting_dir = self.root / topic_name / directory_name
        index = 2
        while meeting_dir.exists():
            meeting_dir = self.root / topic_name / f"{directory_name} ({index})"
            index += 1
        (meeting_dir / "audio").mkdir(parents=True)
        meta = {
            "name": sanitize(name, "会议"),
            "topic": topic_name,
            "started_at": started.isoformat(timespec="seconds"),
            "ended_at": None,
            "duration_s": 0,
            "focus": "",
            "sentence_count": 0,
            "audio": [],
        }
        self._write_meta(meeting_dir, meta)
        return {"id": meeting_dir.name, "topic": topic_name, "meta": meta}

    @synchronized
    def save_session(self, meeting_id: str, payload: dict) -> dict:
        """把一场运行的完整状态写入会议文件夹；重复调用覆盖合并，实现切分并入。"""
        meeting_dir = self._meeting_dir(meeting_id)
        meta = self._read_meta(meeting_dir)
        sentences = payload.get("sentences", [])
        transcript_file = meeting_dir / "transcript.json"
        previous = {}
        if transcript_file.is_file():
            previous = {
                s["source_id"]: s
                for s in json.loads(transcript_file.read_text(encoding="utf-8"))["sentences"]
            }
        for sentence in sentences:
            old = previous.get(sentence["source_id"])
            if old:
                confirmed = [
                    note for note in old.get("annotations", []) if note.get("status") == "confirmed"
                ]
                sentence["annotations"] = [
                    note
                    for note in sentence.get("annotations", [])
                    if note.get("status") != "confirmed"
                ] + confirmed
            if (
                old is not None
                and old.get("revised") is not None
                and (
                    sentence.get("revised") is None
                    or old.get("revision", 0) > sentence.get("revision", 0)
                )
            ):
                sentence["revised"] = old["revised"]
                sentence["deleted"] = old.get("deleted", False)
                sentence["revision_decisions"] = old.get("revision_decisions", [])
                sentence["revision"] = old.get("revision", 0)
                sentence["revision_history"] = old.get("revision_history", [])
            previous[sentence["source_id"]] = sentence
        sentences = list(previous.values())
        terms = confirmed_terms(sentences)
        for sentence in sentences:
            sentence["term_reading"] = source_reading(sentence, terms)
        context_file = meeting_dir / "context.json"
        contexts = (
            json.loads(context_file.read_text(encoding="utf-8")) if context_file.is_file() else []
        )
        versions = {(item["session_id"], item["version"]): item for item in contexts}
        versions.update(
            {(item["session_id"], item["version"]): item for item in payload.get("contexts", [])}
        )
        self._write_json(context_file, list(versions.values()))
        reviews_file = meeting_dir / "reviews.json"
        reviews = (
            json.loads(reviews_file.read_text(encoding="utf-8")) if reviews_file.is_file() else []
        )
        batches = {batch["batch_id"]: batch for batch in reviews}
        batches.update({batch["batch_id"]: batch for batch in payload.get("review_batches", [])})
        self._write_json(reviews_file, list(batches.values()))
        for audio_name in payload.get("new_audio", []):
            if audio_name not in meta["audio"]:
                meta["audio"].append(audio_name)
        audio_sources = {item["id"]: item for item in meta.get("audio_sources", [])}
        audio_sources.update({item["id"]: item for item in payload.get("audio_sources", [])})
        meta["audio_sources"] = list(audio_sources.values())
        completed = set(meta.get("completed_recording_ids", []))
        completed.update(payload.get("completed_recording_ids", []))
        if completed:
            meta["completed_recording_ids"] = sorted(completed)
        checkpoint = payload.get("recording_checkpoint")
        if checkpoint and checkpoint["id"] not in completed and not meta.get("ended_at"):
            meta["recording_checkpoint"] = checkpoint
        elif (
            "recording_checkpoint" in payload
            or meta.get("recording_checkpoint", {}).get("id") in completed
        ):
            meta.pop("recording_checkpoint", None)
        meta["sentence_count"] = len(sentences)
        meta["duration_s"] = payload.get("duration_s", meta.get("duration_s", 0))
        meta["ended_at"] = payload.get("ended_at") or meta.get("ended_at")
        meta["focus"] = payload.get("focus") or meta.get("focus", "")
        transcript_data = {"sentences": sentences}
        transcript_file_prev = (
            json.loads(transcript_file.read_text(encoding="utf-8"))
            if transcript_file.is_file()
            else {}
        )
        # 追加识别中间结果日志，确认原文单独保存
        raw_stream = transcript_file_prev.get("raw_stream", [])
        raw_stream.extend(payload.get("raw_stream", []))
        transcript_data["raw_stream"] = raw_stream
        self._write_json(transcript_file, transcript_data)
        pending_text = meeting_dir / "transcript.txt.next"
        pending_text.write_text(
            "".join(
                sentence["text"]
                for sentence in transcript_data["sentences"]
                if not sentence.get("manual")
            ),
            encoding="utf-8",
        )
        pending_text.replace(meeting_dir / "transcript.txt")
        self._write_meta(meeting_dir, meta)
        return meta

    def import_audio(self, meeting_id: str, source: Path) -> str:
        """把音频收进会议文件夹。PCM16 单声道 16k 原始流补 WAV 头，其余原样复制。"""
        meeting_dir = self._meeting_dir(meeting_id)
        audio_dir = meeting_dir / "audio"
        audio_dir.mkdir(exist_ok=True)
        target_name = source.stem + ".wav" if source.suffix == ".pcm" else source.name
        if (audio_dir / target_name).exists():
            target_name = f"{source.stem}-{secrets.token_hex(4)}{Path(target_name).suffix}"
        target = audio_dir / target_name
        if source.suffix == ".pcm":
            with wave.open(str(target), "wb") as writer:
                writer.setnchannels(1)
                writer.setsampwidth(2)
                writer.setframerate(16000)
                with source.open("rb") as reader:
                    while chunk := reader.read(1024 * 1024):
                        writer.writeframesraw(chunk)
        else:
            shutil.copyfile(source, target)
        return target_name

    # ---------- 会议读取与修改 ----------

    @synchronized
    def check_access(self, meeting_id: str, password: str | None = None) -> None:
        self._check_password(self._meeting_dir(meeting_id), password)

    @synchronized
    def get(self, meeting_id: str, password: str | None) -> dict:
        meeting_dir = self._meeting_dir(meeting_id)
        self._check_password(meeting_dir, password)
        meta = self._read_meta(meeting_dir)
        transcript_file = meeting_dir / "transcript.json"
        transcript_data = (
            json.loads(transcript_file.read_text(encoding="utf-8"))
            if transcript_file.is_file()
            else {"sentences": [], "raw_stream": []}
        )
        sentences = transcript_data["sentences"]
        terms = confirmed_terms(sentences)
        contexts = (
            json.loads((meeting_dir / "context.json").read_text(encoding="utf-8"))
            if (meeting_dir / "context.json").is_file()
            else []
        )
        context = contexts[-1] if contexts else {}
        summary_file = meeting_dir / "summary.md"
        return {
            "id": meeting_dir.name,
            "meta": meta,
            "sentences": sentences,
            "quality": [
                {
                    "source_id": row["source_id"],
                    **source_quality(row, sentences=sentences, context=context),
                }
                for row in sentences
                if not row.get("deleted")
            ],
            "confirmed_terms": terms,
            "raw_stream": transcript_data.get("raw_stream", []),
            "contexts": contexts,
            "review_batches": json.loads((meeting_dir / "reviews.json").read_text(encoding="utf-8"))
            if (meeting_dir / "reviews.json").is_file()
            else [],
            "summary": summary_file.read_text(encoding="utf-8") if summary_file.is_file() else "",
            "rolling_summaries": self.rolling_summaries(meeting_dir, sentences),
            "summary_audit": json.loads(
                (meeting_dir / "summary-audit.json").read_text(encoding="utf-8")
            )
            if (meeting_dir / "summary-audit.json").is_file()
            else None,
            "structure": json.loads((meeting_dir / "structure.json").read_text(encoding="utf-8"))
            if (meeting_dir / "structure.json").is_file()
            else None,
            "translations": self.translations(meeting_dir, sentences),
            "locked": self._locked(meeting_dir),
            "path": str(meeting_dir),
            "audio_rechecks": json.loads(
                (meeting_dir / "audio-rechecks.json").read_text(encoding="utf-8")
            )
            if (meeting_dir / "audio-rechecks.json").is_file()
            else [],
            "audio_recheck_queue": json.loads(
                (meeting_dir / "audio-recheck-queue.json").read_text(encoding="utf-8")
            )
            if (meeting_dir / "audio-recheck-queue.json").is_file()
            else [],
        }

    def rolling_summaries(self, meeting_dir: Path, sentences: list[dict]) -> list[dict]:
        path = meeting_dir / "rolling-summaries.json"
        entries = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        for entry in entries:
            if entry["state"] == "complete" and not candidate_context_valid(entry, sentences):
                entry["state"] = "stale"
                entry["error"] = "引用原稿或前后文已修改，请核对本段小结"
        return entries

    @synchronized
    def save_rolling_summary(
        self, meeting_id: str, entry: dict, password: str | None = None
    ) -> dict:
        directory = self._meeting_dir(meeting_id)
        self._check_password(directory, password)
        path = directory / "rolling-summaries.json"
        entries = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        existing = next((row for row in entries if row["id"] == entry["id"]), None)
        if existing and existing.get("manual"):
            raise MeetingError("人工编辑的过程小结需要本人确认后更新")
        if existing:
            index = entries.index(existing)
            entry = {
                **entry,
                "revision": existing.get("revision", 0) + 1,
                "versions": [
                    *existing.get("versions", []),
                    {key: value for key, value in existing.items() if key != "versions"},
                ],
            }
            entries[index] = entry
        else:
            entry = {**entry, "revision": 0, "versions": []}
            entries.append(entry)
        self._write_json(path, entries)
        self._write_rolling_markdown(directory, entries)
        return entry

    @staticmethod
    def _write_rolling_markdown(directory: Path, entries: list[dict]) -> None:
        lines = ["# 过程小结", ""]
        for entry in entries:
            lines.extend(
                [
                    f"## {entry['start_s'] / 60:.1f}–{entry['end_s'] / 60:.1f} 分钟 · {entry.get('title', '处理中')}",
                    "",
                    f"状态：{entry['state']}",
                    "",
                ]
            )
            if entry.get("manual_text") is not None:
                lines.extend([entry["manual_text"], ""])
            else:
                for section in entry.get("sections", []):
                    lines.extend(["### " + section["title"], ""])
                    for point in section["points"]:
                        ids = "、".join(str(row["source_id"]) for row in point["evidence"])
                        lines.extend(
                            [
                                f"- {point['title']}：{point['detail']}（原句 {ids}；{point['status']}）",
                                "",
                            ]
                        )
                for check in entry.get("checks", []):
                    if check["verdict"] != "clear":
                        lines.extend([f"- 待核实原句 {check['source_id']}：{check['reason']}", ""])
        pending = directory / "rolling-summaries.md.next"
        pending.write_text("\n".join(lines), encoding="utf-8")
        pending.replace(directory / "rolling-summaries.md")

    @synchronized
    def edit_rolling_summary(
        self,
        meeting_id: str,
        entry_id: str,
        text: str,
        expected_revision: int,
        password: str | None,
    ) -> dict:
        directory = self._meeting_dir(meeting_id)
        self._check_password(directory, password)
        path = directory / "rolling-summaries.json"
        entries = json.loads(path.read_text(encoding="utf-8"))
        entry = next((row for row in entries if row["id"] == entry_id), None)
        if entry is None:
            raise MeetingError("过程小结不存在")
        if entry.get("revision", 0) != expected_revision:
            raise MeetingError("过程小结已更新，请重新读取后编辑")
        entry.setdefault("versions", []).append(
            {key: value for key, value in entry.items() if key != "versions"}
        )
        entry.update(manual_text=text, manual=True, revision=expected_revision + 1)
        self._write_json(path, entries)
        self._write_rolling_markdown(directory, entries)
        return entry

    @synchronized
    def save_recheck_queue_job(self, meeting_id: str, job: dict) -> dict:
        directory = self._meeting_dir(meeting_id)
        self._check_password(directory, None)
        job = dict(job)
        if "archive_fingerprint" not in job:
            job["archive_fingerprint"] = self.recheck_fingerprint(
                self.get(meeting_id, None), job["source_ids"]
            )
        path = directory / "audio-recheck-queue.json"
        records = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        records = [record for record in records if record["id"] != job["id"]]
        records.append({key: value for key, value in job.items() if key not in {"key", "results"}})
        pending = path.with_suffix(".next")
        pending.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(path)
        return job

    @staticmethod
    def recheck_fingerprint(detail: dict, source_ids: list[int]) -> str:
        scene = detail["contexts"][-1] if detail["contexts"] else {}
        rows = {row["source_id"]: row for row in detail["sentences"]}
        if any(index not in rows for index in source_ids):
            raise MeetingError("复查原句已经不存在")
        fields = (
            "source_id",
            "text",
            "revised",
            "revision",
            "deleted",
            "start",
            "end",
            "audio_ref",
        )
        basis = {
            "context": {
                key: scene.get(key)
                for key in ("version", "focus", "profile", "topics", "rules", "recognition_context")
            },
            "terms": detail["confirmed_terms"],
            "sentences": [
                {key: rows[index].get(key) for key in fields} for index in sorted(source_ids)
            ],
        }
        return hashlib.sha256(
            json.dumps(basis, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()

    @synchronized
    def recover_recheck_jobs(self) -> dict:
        jobs = []
        skipped_locked = 0
        errors = []
        for topic in sorted(self.root.iterdir()):
            if not topic.is_dir() or topic.is_symlink() or topic.name.startswith("."):
                continue
            if self._locked(topic):
                skipped_locked += 1
                continue
            for directory in sorted(topic.iterdir()):
                if (
                    not directory.is_dir()
                    or directory.is_symlink()
                    or directory.name.startswith(".")
                ):
                    continue
                if self._locked(directory):
                    skipped_locked += 1
                    continue
                path = directory / "audio-recheck-queue.json"
                if not path.is_file():
                    continue
                try:
                    jobs.extend(self._recover_meeting_rechecks(directory, path))
                except (MeetingError, json.JSONDecodeError, OSError) as error:
                    errors.append(
                        {
                            "meeting_id": directory.name,
                            "message": "无法恢复此会议的复查记录：" + str(error),
                        }
                    )
        return {"jobs": jobs, "skipped_locked": skipped_locked, "recovery_errors": errors}

    def _recover_meeting_rechecks(self, directory: Path, path: Path) -> list[dict]:
        jobs = []
        detail = None
        for stored in json.loads(path.read_text(encoding="utf-8")):
            if stored["state"] not in {"queued", "waiting", "running", "cancelled"}:
                continue
            if detail is None:
                detail = self.get(directory.name, None)
            job = dict(stored)
            job.update(
                meeting_id=directory.name,
                meeting_name=detail["meta"]["name"],
                restored=True,
                source_revisions={
                    int(key): value for key, value in stored["source_revisions"].items()
                },
                results=[],
            )
            if not job.get("context_snapshot") or not job.get("archive_fingerprint"):
                job.update(state="error", message="旧任务缺少识别背景快照，请从历史原句手动复识别")
            elif job["archive_fingerprint"] != self.recheck_fingerprint(detail, job["source_ids"]):
                job.update(state="stale", message="原会议内容或背景已修改，旧任务不再恢复")
            else:
                reports = [
                    report
                    for report in detail["audio_rechecks"]
                    if report.get("queue_job_id") == job["id"]
                    and report.get("archive_fingerprint") == job["archive_fingerprint"]
                    and job["source_revisions"].get(report["source_id"])
                    == report["source_revision"]
                ]
                by_source = {report["source_id"]: report for report in reports}
                job["results"] = list(by_source.values())
                if set(job["source_ids"]).issubset(by_source):
                    job.update(state="completed", message="已恢复保存的复识别结果，没有重复识别")
                else:
                    job.update(state="queued", message="已恢复未完成复查，等待当前音频空闲")
            jobs.append(job)
        return jobs

    def recheck_settings(self, default: bool) -> bool:
        path = self.root / ".recheck-settings.json"
        if not path.is_file():
            return default
        enabled = json.loads(path.read_text(encoding="utf-8"))["enabled"]
        if type(enabled) is not bool:
            raise MeetingError("复查设置的enabled必须为布尔值")
        return enabled

    @synchronized
    def save_recheck_settings(self, enabled: bool) -> None:
        path = self.root / ".recheck-settings.json"
        pending = path.with_suffix(".next")
        pending.write_text(json.dumps({"enabled": enabled}), encoding="utf-8")
        pending.replace(path)

    @synchronized
    def save_quality_review(
        self, meeting_id: str, batch: dict, expected_fingerprint: str, password: str | None
    ) -> dict:
        detail = self.get(meeting_id, password)
        ids = [row["source_id"] for row in detail["sentences"]]
        if self.recheck_fingerprint(detail, ids) != expected_fingerprint:
            raise MeetingError("核验期间原稿或会议背景已修改，结果没有应用，请重新检查")
        directory = self._meeting_dir(meeting_id)
        path = directory / "transcript.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        for row in data["sentences"]:
            if row["source_id"] not in batch["source_revisions"]:
                continue
            row.setdefault("semantic_reviews", []).append(batch)
            row["annotations"] = [
                note for note in row.get("annotations", []) if note.get("status") == "confirmed"
            ] + [note for note in batch["annotations"] if note["source_id"] == row["source_id"]]
            assessment = next(
                entry for entry in batch["assessments"] if row["source_id"] in entry["source_ids"]
            )
            decisions = row.get("revision_decisions") or row.get("decisions") or []
            original = copy.deepcopy(decisions[-1]) if decisions else {}
            quality = source_quality(row)
            doubtful = (
                quality["verdict"] in {"unchecked", "suspect", "incomplete"}
                or assessment["relevance"] == "uncertain"
            )
            action = (
                assessment["action_item"] and assessment["relevance"] == "related" and not doubtful
            )
            label = (
                "filtered"
                if assessment["relevance"] == "unrelated"
                else "high_value"
                if action
                else "normal"
            )
            details = copy.deepcopy(original.get("details", {}))
            details["laya_result"] = details.get("laya_result") or original
            details.update(
                semantic_review={
                    **assessment,
                    "batch_id": batch["batch_id"],
                    "model": batch["model"],
                    "api_latency_ms": batch["api_latency_ms"],
                },
                text_quality=quality,
                review_required=doubtful,
            )
            decision = {
                **original,
                "type": "decision",
                "label": label,
                "topic": assessment["topic"],
                "text": source_reading(row, detail["confirmed_terms"]),
                "density": assessment["value"],
                "action_item": action,
                "reasons": ["语段复核：" + assessment["reason"]],
                "details": details,
                "context_version": batch["context_version"],
            }
            row.setdefault("revision_decisions", []).append(decision)
        self._write_json(path, data)
        records = detail["review_batches"] + [batch]
        self._write_json(directory / "reviews.json", records)
        self.mark_summary_stale(meeting_id)
        return self.get(meeting_id, password)

    @synchronized
    def save_audio_recheck(self, meeting_id: str, result: dict, password: str | None) -> dict:
        directory = self._meeting_dir(meeting_id)
        self._check_password(directory, password)
        transcript = json.loads((directory / "transcript.json").read_text(encoding="utf-8"))
        sentence = next(
            (row for row in transcript["sentences"] if row["source_id"] == result["source_id"]),
            None,
        )
        if sentence is None or sentence.get("revision", 0) != result["source_revision"]:
            raise MeetingError("原句已修改，请重新复识别当前版本")
        if not candidate_context_valid(result, transcript["sentences"]):
            raise MeetingError("复识别依据的前后文已经修改，本地旧候选保留，请重新核对")
        if result.get("archive_fingerprint") and result[
            "archive_fingerprint"
        ] != self.recheck_fingerprint(
            self.get(meeting_id, password), result.get("group_source_ids", [result["source_id"]])
        ):
            raise MeetingError("复识别期间会议背景或原稿已修改，结果未保存")
        path = directory / "audio-rechecks.json"
        records = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        same_id = next(
            (index for index, row in enumerate(records) if row["id"] == result["id"]), None
        )
        if same_id is not None:
            records[same_id] = result
            self._write_json(path, records)
            return {"saved": True, "id": result["id"]}
        if result.get("queue_job_id"):
            existing = next(
                (
                    row
                    for row in records
                    if row.get("queue_job_id") == result["queue_job_id"]
                    and row["source_id"] == result["source_id"]
                    and row["source_revision"] == result["source_revision"]
                ),
                None,
            )
            if existing is not None:
                result["id"] = existing["id"]
                records[records.index(existing)] = result
                self._write_json(path, records)
                return {"saved": True, "id": existing["id"]}
        records.append(result)
        pending = path.with_suffix(".next")
        pending.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(path)
        return {"saved": True, "id": result["id"]}

    @synchronized
    def confirm_terms(self, meeting_id: str, entries: list[dict], password: str | None) -> dict:
        directory = self._meeting_dir(meeting_id)
        self._check_password(directory, password)
        file = directory / "transcript.json"
        data = json.loads(file.read_text(encoding="utf-8"))
        sources = {row["source_id"]: row for row in data["sentences"]}
        for entry in entries:
            term = ConfirmedTerm.model_validate(entry)
            for source_id in term.source_ids:
                row = sources.get(source_id)
                if row is None or term.original not in row["text"] or row.get("deleted"):
                    raise MeetingError("术语必须逐字对应未删除的ASR原句")
                row.setdefault("annotations", [])
                row["annotations"] = [
                    note
                    for note in row["annotations"]
                    if not (note.get("status") == "confirmed" and note["original"] == term.original)
                ]
                row["annotations"].append(
                    {
                        **term.model_dump(mode="json", exclude={"source_ids"}),
                        "source_id": source_id,
                        "candidates": [term.canonical],
                        "status": "confirmed",
                        "confirmed_at": datetime.now().isoformat(),
                    }
                )
        terms = confirmed_terms(data["sentences"])
        for row in data["sentences"]:
            row["term_reading"] = source_reading(row, terms)
        file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        self.mark_summary_stale(meeting_id)
        return {"terms": terms}

    @synchronized
    def update_transcript(
        self, meeting_id: str, revisions: list[dict], password: str | None
    ) -> dict:
        meeting_dir = self._meeting_dir(meeting_id)
        self._check_password(meeting_dir, password)
        transcript_file = meeting_dir / "transcript.json"
        if not transcript_file.is_file():
            raise MeetingError("此会议还没有原稿")
        data = json.loads(transcript_file.read_text(encoding="utf-8"))
        by_id = {sentence["source_id"]: sentence for sentence in data["sentences"]}
        rechecks_path = meeting_dir / "audio-rechecks.json"
        rechecks = (
            {item["id"]: item for item in json.loads(rechecks_path.read_text())}
            if rechecks_path.is_file()
            else {}
        )
        for revision in revisions:
            if not revision.get("audio_recheck_id"):
                continue
            report = rechecks.get(revision["audio_recheck_id"])
            sentence = by_id.get(revision["source_id"])
            if (
                report is None
                or sentence is None
                or report["source_id"] != revision["source_id"]
                or report["source_revision"] != sentence.get("revision", 0)
            ):
                raise MeetingError("复识别候选已经过期，请重新核对当前原句")
            if not candidate_context_valid(report, data["sentences"]):
                raise MeetingError("候选依据的前后文已经修改，请重新核对后采纳")
            if revision["text"] not in [
                text
                for candidate in report["candidates"]
                if not candidate["recognition"]["needs_review"]
                for text in candidate["sentences"]
            ]:
                raise MeetingError("采纳内容不在这次实际复识别候选中")
        changed = 0
        for revision in revisions:
            if revision["source_id"] and revision.get("expected_revision") is not None:
                sentence = by_id.get(revision["source_id"])
                if sentence is None or sentence.get("revision", 0) != revision["expected_revision"]:
                    raise MeetingError("原句已经更新，草稿已保留，请重新核对后保存")
        for revision in revisions:
            if revision["source_id"] == 0:
                source_id = max(by_id, default=0) + 1
                sentence = {
                    "source_id": source_id,
                    "text": "",
                    "revised": revision["text"],
                    "start": None,
                    "end": None,
                    "manual": True,
                    "decisions": revision.get("decisions", []),
                    "annotations": [],
                }
                data["sentences"].append(sentence)
                by_id[source_id] = sentence
                changed += 1
                continue
            sentence = by_id.get(revision["source_id"])
            if sentence is None:
                raise MeetingError(f"原句 {revision['source_id']} 不存在")
            sentence.setdefault("revision_history", []).append(
                {
                    "revision": sentence.get("revision", 0),
                    "text": sentence.get("revised")
                    if sentence.get("revised") is not None
                    else sentence["text"],
                    "changed_at": datetime.now().isoformat(),
                }
            )
            sentence["revision"] = sentence.get("revision", 0) + 1
            sentence["revised"] = revision["text"]
            if revision.get("audio_recheck_id"):
                sentence.setdefault("audio_recheck_adoptions", []).append(
                    {
                        "id": revision["audio_recheck_id"],
                        "text": revision["text"],
                        "revision": sentence["revision"],
                        "adopted_at": datetime.now().isoformat(),
                    }
                )
            sentence["deleted"] = revision.get("deleted", False)
            if revision.get("decisions"):
                sentence.setdefault("revision_decisions", []).extend(revision["decisions"])
            changed += 1
        transcript_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        meta = self._read_meta(meeting_dir)
        meta["sentence_count"] = sum(
            not sentence.get("deleted", False) for sentence in data["sentences"]
        )
        meta["summary_stale"] = True
        meta["structure_stale"] = True
        self._write_meta(meeting_dir, meta)
        return {"updated": changed}

    @synchronized
    def update_summary(
        self, meeting_id: str, text: str, password: str | None, expected_revision: int | None = None
    ) -> dict:
        meeting_dir = self._meeting_dir(meeting_id)
        self._check_password(meeting_dir, password)
        meta = self._read_meta(meeting_dir)
        if expected_revision is not None and expected_revision != meta.get("summary_revision", 0):
            raise MeetingError("总结已经更新，草稿已保留，请重新核对后保存")
        self._save_content_version(
            meeting_dir,
            "summary",
            {
                "text": self.get(meeting_id, password)["summary"],
                "revision": meta.get("summary_revision", 0),
                "manual": meta.get("summary_manual", False),
            },
        )
        (meeting_dir / "summary.md").write_text(text, encoding="utf-8")
        (meeting_dir / "summary-audit.json").unlink(missing_ok=True)
        meta.update(
            summary_revision=meta.get("summary_revision", 0) + 1,
            summary_manual=True,
            summary_stale=False,
        )
        meta["structure_stale"] = True
        self._write_meta(meeting_dir, meta)
        return {"saved": True, "revision": meta["summary_revision"]}

    @synchronized
    def write_summary(
        self,
        meeting_id: str,
        text: str,
        expected_sentences: list[dict] | None = None,
        audit: dict | None = None,
        expected_revision: int | None = None,
        replace_manual: bool = False,
    ) -> dict:
        """自动总结生成时写入，不受锁限制之外的内部路径。"""
        meeting_dir = self._meeting_dir(meeting_id)
        meta = self._read_meta(meeting_dir)
        if expected_revision is not None and expected_revision != meta.get("summary_revision", 0):
            raise MeetingError("生成期间总结已被修改，自动结果未覆盖人工内容")
        if meta.get("summary_manual") and not replace_manual:
            raise MeetingError("人工总结已保留；需要重新生成时请在编辑区确认")
        if expected_sentences is not None:
            current = json.loads((meeting_dir / "transcript.json").read_text(encoding="utf-8"))[
                "sentences"
            ]
            if current != expected_sentences:
                raise MeetingError("原稿或判断已更新，请按当前内容重新生成总结")
        previous = meeting_dir / "summary.md"
        if previous.is_file():
            self._save_content_version(
                meeting_dir,
                "summary",
                {
                    "text": previous.read_text(encoding="utf-8"),
                    "revision": meta.get("summary_revision", 0),
                    "manual": meta.get("summary_manual", False),
                },
            )
        previous.write_text(text, encoding="utf-8")
        audit_file = meeting_dir / "summary-audit.json"
        if audit is not None:
            audit_file.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            audit_file.unlink(missing_ok=True)
        meta.update(summary_revision=meta.get("summary_revision", 0) + 1, summary_manual=False)
        meta["summary_stale"] = False
        meta["structure_stale"] = True
        self._write_meta(meeting_dir, meta)
        return {"saved": True}

    @synchronized
    def mark_summary_stale(self, meeting_id: str) -> None:
        directory = self._meeting_dir(meeting_id)
        meta = self._read_meta(directory)
        meta["summary_stale"] = True
        meta["structure_stale"] = True
        self._write_meta(directory, meta)

    @synchronized
    def summary_checkpoint(self, meeting_id: str, password: str | None = None) -> Path:
        directory = self._meeting_dir(meeting_id)
        self._check_password(directory, password)
        return directory / "summary-progress.json"

    @synchronized
    def structure_checkpoint(self, meeting_id: str, password: str | None = None) -> Path:
        directory = self._meeting_dir(meeting_id)
        self._check_password(directory, password)
        return directory / "structure-progress.json"

    @synchronized
    def write_structure(
        self,
        meeting_id: str,
        structure: dict,
        expected_sentences: list[dict],
        password: str | None = None,
        expected_revision: int | None = None,
        replace_manual: bool = False,
    ) -> dict:
        directory = self._meeting_dir(meeting_id)
        self._check_password(directory, password)
        existing_path = directory / "structure.json"
        previous = (
            json.loads(existing_path.read_text(encoding="utf-8"))
            if existing_path.is_file()
            else None
        )
        version = previous.get("revision", 0) if previous else 0
        if expected_revision is not None and expected_revision != version:
            raise MeetingError("生成期间结构图已被修改，自动结果未覆盖人工内容")
        if previous and previous.get("manual") and not replace_manual:
            raise MeetingError("人工结构图已保留；需要重新生成时请在编辑区确认")
        current = json.loads((directory / "transcript.json").read_text(encoding="utf-8"))[
            "sentences"
        ]
        if current != expected_sentences:
            raise MeetingError("原稿或判断已更新，请重新生成结构图")
        meta = self._read_meta(directory)
        audit_file = directory / "summary-audit.json"
        audit = (
            json.loads(audit_file.read_text(encoding="utf-8"))
            if audit_file.is_file() and not meta.get("summary_stale", False)
            else None
        )
        if "summary_review_fingerprint" in structure and structure[
            "summary_review_fingerprint"
        ] != source_fingerprint([audit]):
            raise MeetingError("总结复核已更新，请按当前依据重新生成结构图")
        if previous:
            self._save_content_version(directory, "structure", previous)
        structure.update(revision=version + 1, manual=False)
        existing_path.write_text(
            json.dumps(structure, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        meta["structure_stale"] = False
        self._write_meta(directory, meta)
        return {"saved": True}

    def _save_content_version(self, directory: Path, name: str, value: dict) -> None:
        path = directory / (name + "-history.json")
        history = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        history.append({"saved_at": datetime.now().isoformat(), "content": value})
        pending = path.with_suffix(".next")
        pending.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(path)

    def translations(self, directory: Path, sentences: list[dict]) -> list[dict]:
        path = directory / "translations.json"
        entries = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        by_id = {row["source_id"]: row for row in sentences}
        return [
            {
                **entry,
                "stale": entry["source_id"] not in by_id
                or by_id[entry["source_id"]].get("deleted", False)
                or entry["source_revision"] != by_id[entry["source_id"]].get("revision", 0),
            }
            for entry in entries
        ]

    @synchronized
    def update_translations(
        self,
        meeting_id: str,
        updates: list[dict],
        password: str | None,
        *,
        origin="manual",
        model=None,
    ) -> list[dict]:
        detail = self.get(meeting_id, password)
        directory = self._meeting_dir(meeting_id)
        sources = {row["source_id"]: row for row in detail["sentences"] if not row.get("deleted")}
        entries = {
            (entry["source_id"], entry["language"]): entry for entry in detail["translations"]
        }
        keys = [(entry["source_id"], entry["language"]) for entry in updates]
        if len(set(keys)) != len(keys):
            raise MeetingError("本次保存含重复译文")
        for update in updates:
            source = sources.get(update["source_id"])
            previous = entries.get((update["source_id"], update["language"]))
            if source is None or source.get("revision", 0) != update["source_revision"]:
                raise MeetingError("原文已经变化，译文草稿已保留，请重新核对")
            if (previous.get("revision", 0) if previous else 0) != update["expected_revision"]:
                raise MeetingError("译文已经更新，草稿已保留，请重新核对")
        for update in updates:
            key = (update["source_id"], update["language"])
            previous = entries.get(key)
            history = list(previous.get("history", [])) if previous else []
            if previous:
                history.append(
                    {
                        name: value
                        for name, value in previous.items()
                        if name not in {"history", "stale"}
                    }
                )
            entries[key] = {
                name: value for name, value in update.items() if name != "expected_revision"
            }
            entries[key].update(
                revision=update["expected_revision"] + 1,
                origin=origin,
                model=model,
                modified_at=datetime.now().isoformat(),
                history=history,
            )
        path = directory / "translations.json"
        pending = path.with_suffix(".next")
        pending.write_text(
            json.dumps(list(entries.values()), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        pending.replace(path)
        return self.translations(directory, detail["sentences"])

    @synchronized
    def edit_structure(self, meeting_id: str, edit) -> dict:
        detail = self.get(meeting_id, edit.password or None)
        directory = self._meeting_dir(meeting_id)
        previous = detail["structure"]
        version = previous.get("revision", 0) if previous else 0
        if version != edit.expected_revision:
            raise MeetingError("结构图已经更新，草稿已保留，请重新核对")
        sources = {row["source_id"]: row for row in detail["sentences"] if not row.get("deleted")}
        referenced = {
            index
            for section in edit.sections
            for point in section.points
            for index in point.source_ids
        }
        if not referenced <= sources.keys() or any(
            edit.source_revisions.get(index) != sources[index].get("revision", 0)
            for index in referenced
        ):
            raise MeetingError("引用原句已经更新或删除，请核对引用后保存")
        sections = []
        for section in edit.sections:
            points = []
            for point in section.points:
                points.append(
                    {
                        "title": point.title,
                        "detail": point.detail,
                        "kind": point.kind,
                        "manual": True,
                        "evidence": [
                            {
                                "source_id": index,
                                "quote": sources[index]["text"],
                                "reading": source_reading(
                                    sources[index], detail["confirmed_terms"]
                                ),
                            }
                            for index in dict.fromkeys(point.source_ids)
                        ],
                    }
                )
            sections.append({"title": section.title, "points": points})
        if previous:
            self._save_content_version(directory, "structure", previous)
        result = {
            "title": edit.title,
            "sections": sections,
            "covered_source_ids": sorted(referenced),
            "parts": 0,
            "model": "人工编辑",
            "manual": True,
            "revision": version + 1,
            "modified_at": datetime.now().isoformat(),
        }
        path = directory / "structure.json"
        pending = path.with_suffix(".next")
        pending.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(path)
        meta = self._read_meta(directory)
        meta["structure_stale"] = False
        self._write_meta(directory, meta)
        return result

    def rename(self, meeting_id: str, new_name: str, password: str | None) -> dict:
        meeting_dir = self._meeting_dir(meeting_id)
        self._check_password(meeting_dir, password)
        meta = self._read_meta(meeting_dir)
        meta["name"] = sanitize(new_name, meta["name"])
        self._write_meta(meeting_dir, meta)
        return {"name": meta["name"]}

    def move(self, meeting_id: str, new_topic: str, password: str | None) -> dict:
        meeting_dir = self._meeting_dir(meeting_id)
        self._check_password(meeting_dir, password)
        topic_name = sanitize(new_topic, DEFAULT_TOPIC)
        target_dir = self.root / topic_name
        target_dir.mkdir(exist_ok=True)
        self._check_password(target_dir, password)
        destination = target_dir / meeting_dir.name
        if destination.exists():
            raise MeetingError("目标主题下已有同名会议")
        meeting_dir.rename(destination)
        meta = self._read_meta(destination)
        meta["topic"] = topic_name
        self._write_meta(destination, meta)
        return {"topic": topic_name, "id": destination.name}

    def delete(self, meeting_id: str, password: str | None) -> dict:
        meeting_dir = self._meeting_dir(meeting_id)
        self._check_password(meeting_dir, password)
        shutil.rmtree(meeting_dir)
        return {"deleted": meeting_id}

    def lock(self, meeting_id: str, password: str) -> dict:
        meeting_dir = self._meeting_dir(meeting_id)
        if self._locked(meeting_dir.parent):
            raise MeetingError("主题已上锁，请先解除主题锁")
        if self._locked(meeting_dir):
            raise MeetingError("此会议已上锁")
        salt = secrets.token_hex(8)
        digest = hashlib.sha256((salt + password).encode()).hexdigest()
        (meeting_dir / LOCK_FILE).write_text(
            json.dumps({"salt": salt, "hash": digest}), encoding="utf-8"
        )
        return {"locked": True}

    def unlock(self, meeting_id: str, password: str) -> dict:
        meeting_dir = self._meeting_dir(meeting_id)
        self._check_password(meeting_dir, password)
        (meeting_dir / LOCK_FILE).unlink()
        return {"locked": False}
