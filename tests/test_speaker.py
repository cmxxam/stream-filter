import numpy as np
import pytest
import soundfile as sf

from stream_filter.config import REPO_ROOT

MODEL = REPO_ROOT / "models" / "asr" / "campplus" / "campplus.onnx"
AUDIO = REPO_ROOT / "fixtures" / "speaker"

pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not MODEL.exists(), reason="缺少 models/asr/campplus/campplus.onnx，先在模型管理中下载"
    ),
    pytest.mark.skipif(
        not AUDIO.exists(),
        reason="缺少 fixtures/speaker 本地测试音频（zh-a.wav、en-a.wav、en-b.wav）",
    ),
]


@pytest.fixture(scope="module")
def labeler():
    from stream_filter.asr.speaker import SpeakerLabeler

    return SpeakerLabeler(str(MODEL))


def load_chunk(name, start_s=0.0, seconds=5.0):
    info = sf.info(AUDIO / name)
    sr = info.samplerate
    data, _ = sf.read(AUDIO / name, start=round(start_s * sr), frames=round(seconds * sr))
    if data.ndim > 1:
        data = data[:, 0]
    return data.astype(np.float32)


def test_same_speaker_segments_get_same_label(labeler):
    first = labeler.label(load_chunk("zh-a.wav", 0.0))
    second = labeler.label(load_chunk("zh-a.wav", 4.0))
    assert first == 1
    assert second == 1


def test_different_speakers_get_different_labels(labeler):
    labeler.reset()
    assert labeler.label(load_chunk("zh-a.wav")) == 1
    assert labeler.label(load_chunk("en-a.wav")) == 2


def test_short_segment_is_not_labeled(labeler):
    assert labeler.label(load_chunk("zh-a.wav", 0.0, seconds=0.5)) is None


def test_reset_starts_numbering_from_one(labeler):
    labeler.reset()
    assert labeler.label(load_chunk("en-a.wav")) == 1


def test_threshold_must_be_valid():
    from stream_filter.asr.speaker import SpeakerLabeler

    with pytest.raises(ValueError):
        SpeakerLabeler(str(MODEL), threshold=0.0)
