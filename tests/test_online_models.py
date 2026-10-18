import json

import pytest
from pydantic import ValidationError

from stream_filter.asr.online import FunAsrSettings, FunAsrStream


def base_settings(**overrides):
    values = {"workspace_id": "ws-test-1"}
    values.update(overrides)
    return FunAsrSettings.model_validate(values)


def test_default_model_is_fun_asr_realtime():
    assert base_settings().model == "fun-asr-realtime"


def test_known_and_custom_models_accepted():
    assert base_settings(model="qwen-audio-3.1-asr-flash-streaming").model == (
        "qwen-audio-3.1-asr-flash-streaming"
    )
    assert base_settings(model="custom-vendor-asr.v2").model == "custom-vendor-asr.v2"


def test_model_name_whitelist_rejects_unsafe_names():
    for bad in ("qwen audio", "模型名", "a" * 81, "model;drop"):
        with pytest.raises(ValidationError):
            base_settings(model=bad)


def test_endpoint_uses_workspace_and_region():
    assert base_settings().endpoint == (
        "wss://ws-test-1.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference"
    )


def test_custom_base_url_overrides_endpoint():
    settings = base_settings(base_url="wss://asr.example.com/stream/", workspace_id="")
    assert settings.endpoint == "wss://asr.example.com/stream"


def test_plain_ws_only_allowed_for_loopback():
    assert base_settings(base_url="ws://127.0.0.1:9000/stream").endpoint == (
        "ws://127.0.0.1:9000/stream"
    )
    with pytest.raises(ValidationError):
        base_settings(base_url="ws://asr.example.com/stream")
    with pytest.raises(ValidationError):
        base_settings(base_url="https://asr.example.com/stream")
    with pytest.raises(ValidationError):
        base_settings(base_url="wss://user:pass@asr.example.com/stream")


def test_endpoint_without_workspace_or_url_raises():
    with pytest.raises(ValueError):
        _ = base_settings(workspace_id="").endpoint


def test_run_task_payload_carries_selected_model():
    stream = FunAsrStream(
        {"workspace_id": "ws-test-1", "model": "qwen-audio-3.1-asr-flash-streaming"}
    )
    payload = stream.run_task_payload({})
    assert payload["model"] == "qwen-audio-3.1-asr-flash-streaming"
    assert payload["function"] == "recognition"
    assert payload["parameters"]["format"] == "pcm"
    assert payload["parameters"]["sample_rate"] == 16000


def test_command_carries_task_id_and_action():
    stream = FunAsrStream({"workspace_id": "ws-test-1"})
    message = json.loads(stream.command("run-task", {"model": "x"}))
    assert message["header"]["action"] == "run-task"
    assert message["header"]["task_id"] == stream.task_id


def test_online_services_keeps_jev_value_for_saved_configs():
    from stream_filter.server.app import OnlineServices

    saved = OnlineServices(decision_provider="jev")
    assert saved.decision_provider == "jev"
    assert saved.fun_asr_model == "fun-asr-realtime"


def test_online_services_rejects_unsafe_custom_base_url():
    from pydantic import ValidationError as ModelValidationError

    from stream_filter.server.app import OnlineServices

    with pytest.raises(ModelValidationError):
        OnlineServices(fun_asr_base_url="ws://asr.example.com/stream")
    accepted = OnlineServices(fun_asr_base_url="wss://asr.example.com/stream")
    assert accepted.fun_asr_base_url == "wss://asr.example.com/stream"
