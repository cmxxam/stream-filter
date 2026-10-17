import pytest

from stream_filter.server.response_policy import (
    PRESETS,
    apply_response_policy,
    normalize_rolling_interval,
    response_policy,
)


def test_presets_default_to_two_minute_rolling():
    for preset in PRESETS:
        policy = response_policy(preset, None, "sensevoice")
        assert policy["rolling_summary_s"] == 120


def test_custom_policy_keeps_user_max_wait_and_rolling():
    policy = response_policy("custom", 20, "sensevoice", rolling_summary_s=180)
    assert policy["max_wait_s"] == 20
    assert policy["rolling_summary_s"] == 180


def test_invalid_preset_rejected():
    with pytest.raises(ValueError):
        response_policy("turbo", None, "sensevoice")


def test_rolling_interval_accepts_zero_and_range():
    assert normalize_rolling_interval(0) == 0
    assert normalize_rolling_interval(30) == 30
    assert normalize_rolling_interval(600) == 600


def test_rolling_interval_rejects_bad_values():
    for bad in (15, 700, "300", None):
        with pytest.raises(ValueError):
            normalize_rolling_interval(bad)


def test_apply_policy_wires_rolling_into_config():
    from stream_filter.config import load_config
    from stream_filter.server.app import create_app

    config = load_config()
    app = create_app(config, enable_summary=False)
    policy = response_policy("balanced", None, "sensevoice", rolling_summary_s=0)
    apply_response_policy(policy, config, app.state.live, app.state.quality, app.state.pipeline)
    assert config["rolling_summary_s"] == 0
    assert config["response_policy"] == policy
    assert app.state.live.asr.config["live_max_utterance_s"] == policy["max_wait_s"]
    assert app.state.quality.interval_s == policy["review_wait_s"]
    assert app.state.pipeline.slow.flush_seconds == policy["summary_wait_s"]
