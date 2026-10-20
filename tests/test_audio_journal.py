import asyncio
import hashlib
import json
import os
import uuid
import wave
from pathlib import Path

import pytest

from stream_filter.asr.audio_journal import AudioJournal


async def test_slice_reads_do_not_move_sequential_recognition_cursor(tmp_path):
    pcm = b"".join(bytes([marker, 0]) * 16000 for marker in (1, 2, 3, 4))
    journal = AudioJournal(tmp_path / "slices")
    try:
        journal.append(pcm)
        stream = journal.chunks(64000)
        assert await anext(stream) == pcm[:64000]
        assert await asyncio.to_thread(journal.read_pcm, 0, 48000) == pcm[:48000]
        assert journal.read_pcm(32000, 75200) == pcm[32000:75200]
        assert journal.reader.tell() == journal.read == 64000
        journal.finish()
        assert b"".join([block async for block in stream]) == pcm[64000:]
    finally:
        journal.close()
    with pytest.raises(RuntimeError, match="已经关闭"):
        journal.read_pcm(0, 2)


async def test_slice_at_saved_boundary_does_not_lose_unconsumed_tail(tmp_path):
    journal = AudioJournal(tmp_path / "tail")
    try:
        pcm = b"\x01\x00" * 35200
        journal.append(pcm)
        stream = journal.chunks(64000)
        assert await anext(stream) == pcm[:64000]
        assert journal.read_pcm(0, 75201) == pcm
        assert journal.read_pcm(-1, 3) == pcm[:2]
        journal.finish()
        assert [block async for block in stream] == [pcm[64000:]]
        assert journal.read == journal.written == len(pcm)
    finally:
        journal.close()


async def test_ten_minutes_of_pcm_survives_interleaved_slice_reads(tmp_path):
    """Accelerated data integrity check; not ten minutes of real capture or ASR."""
    journal = AudioJournal(tmp_path / "ten-minutes")
    expected, actual = hashlib.sha256(), hashlib.sha256()

    async def produce():
        for second in range(600):
            pcm = second.to_bytes(2, "little") * 16000
            expected.update(pcm)
            journal.append(pcm)
            await asyncio.sleep(0)
        journal.finish()

    try:
        producer = asyncio.create_task(produce())
        async for pcm in journal.chunks(32000):
            actual.update(pcm)
            if journal.read % 320000 == 0:
                await asyncio.to_thread(
                    journal.read_pcm, max(0, journal.read - 48000), journal.read + 11200
                )
        await producer
        assert journal.read == journal.written == 600 * 32000
        assert actual.digest() == expected.digest()
    finally:
        journal.close()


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
