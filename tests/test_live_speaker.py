import asyncio

import numpy as np
import pytest
import soundfile as sf

from stream_filter.config import REPO_ROOT, load_config
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.pipeline import FilterPipeline

MODEL = REPO_ROOT / "models" / "asr" / "campplus" / "campplus.onnx"
AUDIO = REPO_ROOT / "fixtures" / "speaker"

pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not MODEL.exists(), reason="缺少 models/asr/campplus/campplus.onnx，先在模型管理中下载"
    ),
    pytest.mark.skipif(not AUDIO.exists(), reason="缺少 fixtures/speaker 本地测试音频"),
]


@pytest.fixture
def loaded_audio():
    chunks = {}
    for name in ("zh-a.wav", "en-a.wav"):
        data, sr = sf.read(AUDIO / name)
        if data.ndim > 1:
            data = data[:, 0]
        chunks[name] = (data.astype(np.float32), sr)
    return chunks


def build_session(labeler):
    from stream_filter.asr.engine import AsrEvent
    from stream_filter.server.live_audio import LiveAudioSession

    config = load_config()
    pipeline = FilterPipeline(config, LayaEngine.from_config(config))
    session = LiveAudioSession(pipeline, None, asyncio.Lock(), speaker_labeler=labeler)
    return session, AsrEvent


def test_finished_sentence_gets_speaker_label(loaded_audio, tmp_path):
    from stream_filter.asr.audio_journal import AudioJournal
    from stream_filter.asr.contextual import RecognitionResult
    from stream_filter.asr.speaker import SpeakerLabeler

    labeler = SpeakerLabeler(str(MODEL))
    session, AsrEvent = build_session(labeler)
    session.journal = AudioJournal(tmp_path / "run1")
    data, sr = loaded_audio["zh-a.wav"]
    session.journal.append((data[: sr * 5] * 32768).astype("<i2").tobytes())

    event = AsrEvent(kind="line", text="测试句子", start=0.0, end=5.0, final_sentence=True)
    front = RecognitionResult([event])
    asyncio.run(session._events(front, offset=0.0))

    assert session.pipeline.transcript()[-1]["speaker"] == 1


def test_second_speaker_gets_next_label(loaded_audio, tmp_path):
    from stream_filter.asr.audio_journal import AudioJournal
    from stream_filter.asr.contextual import RecognitionResult
    from stream_filter.asr.speaker import SpeakerLabeler

    labeler = SpeakerLabeler(str(MODEL))
    session, AsrEvent = build_session(labeler)
    session.journal = AudioJournal(tmp_path / "run2")
    zh, sr = loaded_audio["zh-a.wav"]
    en, _ = loaded_audio["en-a.wav"]
    session.journal.append((zh[: sr * 5] * 32768).astype("<i2").tobytes())
    session.journal.append((en[: sr * 5] * 32768).astype("<i2").tobytes())

    first = AsrEvent(kind="line", text="一", start=0.0, end=5.0, final_sentence=True)
    second = AsrEvent(kind="line", text="二", start=5.0, end=10.0, final_sentence=True)
    asyncio.run(session._events(RecognitionResult([first]), offset=0.0))
    asyncio.run(session._events(RecognitionResult([second]), offset=0.0))

    assert session.pipeline.transcript()[0]["speaker"] == 1
    assert session.pipeline.transcript()[1]["speaker"] == 2


def test_partial_events_skip_labeling(loaded_audio, tmp_path):
    from stream_filter.asr.audio_journal import AudioJournal
    from stream_filter.asr.contextual import RecognitionResult
    from stream_filter.asr.speaker import SpeakerLabeler

    labeler = SpeakerLabeler(str(MODEL))
    session, AsrEvent = build_session(labeler)
    session.journal = AudioJournal(tmp_path / "run3")
    zh, sr = loaded_audio["zh-a.wav"]
    session.journal.append((zh[: sr * 5] * 32768).astype("<i2").tobytes())

    partial = AsrEvent(kind="partial", text="未完", start=0.0, end=5.0)
    asyncio.run(session._events(RecognitionResult([partial]), offset=0.0))
    assert partial.speaker is None
    assert session.pipeline.current_preview["text"] == "未完"
    assert session.pipeline.transcript() == []


def test_labeler_absent_keeps_events_flow(tmp_path):
    from stream_filter.asr.audio_journal import AudioJournal
    from stream_filter.asr.contextual import RecognitionResult
    from stream_filter.asr.engine import AsrEvent
    from stream_filter.server.live_audio import LiveAudioSession

    config = load_config()
    pipeline = FilterPipeline(config, LayaEngine.from_config(config))
    session = LiveAudioSession(pipeline, None, asyncio.Lock(), speaker_labeler=None)
    session.journal = AudioJournal(tmp_path / "run4")
    event = AsrEvent(kind="line", text="无标注器", start=0.0, end=5.0, final_sentence=True)
    asyncio.run(session._events(RecognitionResult([event]), offset=0.0))
    assert session.pipeline.transcript()[0]["speaker"] is None
    assert session.pipeline.transcript()[0]["text"] == "无标注器"
