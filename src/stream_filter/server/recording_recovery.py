import os
import uuid
import wave
from datetime import datetime
from pathlib import Path

import psutil

from stream_filter.server.meetings import MeetingError


def recover_recordings(store, recording_root: Path) -> list[dict]:
    owners = {
        process.pid: process.info["create_time"] for process in psutil.process_iter(["create_time"])
    }
    recovered = []
    for topic in sorted(store.root.iterdir()):
        if (
            not topic.is_dir()
            or topic.is_symlink()
            or topic.name.startswith(".")
            or store._locked(topic)
        ):
            continue
        for directory in sorted(topic.iterdir()):
            if (
                not directory.is_dir()
                or directory.is_symlink()
                or directory.name.startswith(".")
                or store._locked(directory)
            ):
                continue
            meta = store._read_meta(directory)
            checkpoint = meta.get("recording_checkpoint")
            if not checkpoint:
                continue
            if (
                checkpoint["owner_pid"] in owners
                and owners[checkpoint["owner_pid"]] == checkpoint["owner_started_at"]
            ):
                continue
            uuid.UUID(checkpoint["id"])
            journal = recording_root / checkpoint["id"]
            source = journal / "audio.pcm"
            if journal.is_symlink() or source.is_symlink() or not source.is_file():
                raise MeetingError("中断录音的原始声音不存在，已保留会议和检查点")
            size = source.stat().st_size
            if size % 2:
                raise MeetingError("中断录音包含不完整样本，原始声音已保留")
            name = "恢复录音-" + checkpoint["id"] + ".wav"
            destination = directory / "audio" / name
            pending = destination.with_suffix(".wav.next")
            with pending.open("wb") as output:
                with wave.open(output, "wb") as writer, source.open("rb") as reader:
                    writer.setnchannels(1)
                    writer.setsampwidth(2)
                    writer.setframerate(16000)
                    while chunk := reader.read(1024 * 1024):
                        writer.writeframesraw(chunk)
                output.flush()
                os.fsync(output.fileno())
            pending.replace(destination)
            if name not in meta["audio"]:
                meta["audio"].append(name)
            sources = {item["id"]: item for item in meta.get("audio_sources", [])}
            sources[checkpoint["id"]] = {
                "id": checkpoint["id"],
                "kind": "pcm",
                "offset": checkpoint["offset"],
                "name": name,
            }
            meta["audio_sources"] = list(sources.values())
            meta["completed_recording_ids"] = sorted(
                set(meta.get("completed_recording_ids", [])) | {checkpoint["id"]}
            )
            meta["duration_s"] = max(
                meta.get("duration_s") or 0, checkpoint["recorded_before_s"] + size / 32000
            )
            meta["ended_at"] = datetime.fromtimestamp(source.stat().st_mtime).isoformat(
                timespec="seconds"
            )
            meta["recording_recovered_at"] = datetime.now().isoformat(timespec="seconds")
            meta["recording_interrupted"] = True
            meta["unconfirmed_audio_seconds"] = round(
                max(0, size / 32000 - checkpoint["confirmed_seconds"]), 1
            )
            meta.pop("recording_checkpoint")
            store._write_meta(directory, meta)
            recovered.append(
                {
                    "meeting_id": directory.name,
                    "recorded_seconds": size / 32000,
                    "unconfirmed_audio_seconds": meta["unconfirmed_audio_seconds"],
                }
            )
    return recovered
