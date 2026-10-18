import asyncio
import json
import os
import uuid
import wave
from pathlib import Path

import pytest

from stream_filter.asr.audio_journal import AudioJournal


async def test_real_capture_survives_more_than_thirty_seconds_backlog(tmp_path):
    root = Path(__file__).resolve().parents[1]
    recording = Path(os.environ.get("STREAM_FILTER_TEST_AUDIO", root / "fixtures/meeting.wav"))
    if not recording.exists():
        pytest.skip("请通过STREAM_FILTER_TEST_AUDIO指定真实16kHz单声道PCM16录音")
    with wave.open(str(recording), "rb") as audio:
        pcm = audio.readframes(audio.getnframes())
    directory = tmp_path / uuid.uuid4().hex
    journal = AudioJournal(directory)
    try:
        # 原采集连续写入两遍，读取方在全部写完之后才开始消费。
        for offset in range(0, len(pcm), 3200):
            journal.append(pcm[offset : offset + 3200])
        for offset in range(0, len(pcm), 3200):
            journal.append(pcm[offset : offset + 3200])
        assert journal.written > 60 * 32000
        journal.finish()
        received = b"".join([chunk async for chunk in journal.chunks(64000)])
        assert received == pcm + pcm
        assert journal.path.read_bytes() == received
        assert journal.read == journal.written
        events = [
            json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()
        ]
        assert events[-1]["type"] == "capture_finished"
    finally:
        journal.close()


async def test_waiting_reader_receives_saved_real_audio(tmp_path):
    root = Path(__file__).resolve().parents[1]
    recording = Path(os.environ.get("STREAM_FILTER_TEST_AUDIO", root / "fixtures/meeting.wav"))
    if not recording.exists():
        pytest.skip("请通过STREAM_FILTER_TEST_AUDIO指定真实16kHz单声道PCM16录音")
    with wave.open(str(recording), "rb") as audio:
        pcm = audio.readframes(32000)
    journal = AudioJournal(tmp_path / uuid.uuid4().hex)
    stream = journal.chunks(64000)
    waiting = asyncio.create_task(anext(stream))
    await asyncio.sleep(0)
    assert not waiting.done()
    journal.append(pcm)
    assert await waiting == pcm
    journal.finish()
    assert [chunk async for chunk in stream] == []
    journal.close()
