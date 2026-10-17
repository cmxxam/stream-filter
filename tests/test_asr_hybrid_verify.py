import pytest

from stream_filter.asr.hybrid_verify import AsrHybridVerifier, normalize_text, texts_agree
from stream_filter.server.app import OnlineServices


def test_normalize_strips_punctuation_case_and_traditional():
    assert normalize_text("Hello, 世界！") == "hello世界"
    assert normalize_text("聲頁的「函數」依賴。") == normalize_text("声页的函数依赖")
    assert normalize_text("第３章") == "第3章"


def test_texts_agree_preserves_actual_content():
    assert texts_agree("不同的X对应不同的Y。", "不同的ｘ对应不同的ｙ")
    assert not texts_agree("先把白菜烫一下", "先把娃娃菜烫一下")
    assert not texts_agree("有内容的原句", "  ")


def test_verify_sampling_rules():
    verifier = AsrHybridVerifier(
        {"mode": "verify", "sample_interval": 10, "sample_always": "digits"},
        {"online_provider": "local"},
    )
    assert verifier.should_verify(10, "普通句子", [])
    assert not verifier.should_verify(13, "普通句子", [])
    assert verifier.should_verify(13, "第3条规则", [])
    assert not verifier.should_verify(13, "函数依赖", ["函数依赖"])
    both = AsrHybridVerifier({"mode": "verify", "sample_always": "both"}, {})
    assert both.should_verify(7, "包含术语函数依赖", ["函数依赖"])


def test_share_checks_every_sentence_and_invalid_modes_rejected():
    share = AsrHybridVerifier({"mode": "share"}, {})
    assert share.should_verify(1, "任何句子", [])
    with pytest.raises(ValueError):
        AsrHybridVerifier({"mode": "turbo"}, {})
    with pytest.raises(ValueError):
        AsrHybridVerifier({"mode": "verify", "sample_always": "all"}, {})


def test_cloud_resolution_is_independent_of_local_recognition():
    verifier = AsrHybridVerifier({"mode": "verify"}, {"online_provider": "local"})
    with pytest.raises(ValueError):
        _ = verifier.cloud
    funasr = AsrHybridVerifier(
        {"mode": "verify", "provider": "fun-asr"},
        {"online_provider": "local", "fun_asr": {"workspace_id": "ws-1"}},
    )
    assert funasr.cloud.engine == "fun-asr-realtime"
    groq = AsrHybridVerifier(
        {"mode": "share", "provider": "groq"},
        {"online_provider": "local", "groq": {}},
    )
    assert groq.cloud.engine == "whisper-large-v3-turbo"


def test_online_services_exposes_independent_hybrid_selection():
    settings = OnlineServices(
        asr_provider="hybrid", asr_hybrid_provider="groq", asr_hybrid_mode="share"
    )
    assert settings.asr_provider == "hybrid"
    assert settings.asr_hybrid_provider == "groq"
    assert settings.asr_hybrid_mode == "share"
    assert OnlineServices().asr_provider == "local"
