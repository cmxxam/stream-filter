import uuid

import numpy as np
import pytest
import soundfile as sf

from stream_filter.asr.file_source import FileAudioSource
from stream_filter.config import REPO_ROOT


@pytest.fixture
def audio_path():
    directory = REPO_ROOT / ".scratch" / f"test-file-source-{uuid.uuid4().hex}"
    directory.mkdir(parents=True)
    path = directory / "input.wav"
    yield path
    path.unlink()
    directory.rmdir()


async def test_16khz_float_audio_keeps_amplitude_when_converted_to_pcm16(audio_path):
    sf.write(audio_path, np.array([0.25, -0.5, 0.75], dtype=np.float32), 16000, subtype="FLOAT")
    source = FileAudioSource(str(audio_path))
    pcm = b"".join([chunk async for chunk in source.chunks_async()])
    assert np.frombuffer(pcm, dtype=np.int16).tolist() == [8191, -16383, 24575]
    source.close()


async def test_stereo_audio_is_downmixed_without_losing_signal(audio_path):
    data = np.array([[0.25, 0.75], [-0.25, -0.75]], dtype=np.float32)
    sf.write(audio_path, data, 16000, subtype="FLOAT")
    source = FileAudioSource(str(audio_path))
    pcm = b"".join([chunk async for chunk in source.chunks_async()])
    assert np.frombuffer(pcm, dtype=np.int16).tolist() == [16383, -16383]
    source.close()


async def test_48khz_file_produces_16khz_chunks_and_retains_amplitude(audio_path):
    sf.write(audio_path, np.full(4800, 0.5, dtype=np.float32), 48000, subtype="FLOAT")
    source = FileAudioSource(str(audio_path), chunk_ms=25)
    chunks = [chunk async for chunk in source.chunks_async()]
    assert [len(chunk) for chunk in chunks] == [800, 800, 800, 800]
    assert np.frombuffer(b"".join(chunks), dtype=np.int16).tolist() == [16383] * 1600
    source.close()
