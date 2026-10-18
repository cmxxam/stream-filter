PRESETS = {
    "fast": {
        "utterance": 6,
        "minimum": 2,
        "preview": 2,
        "preview_interval": 3,
        "review": 8,
        "characters": 100,
        "summary": 20,
        "sentences": 6,
    },
    "balanced": {
        "utterance": 12,
        "minimum": 4,
        "preview": 3,
        "preview_interval": 6,
        "review": 15,
        "characters": 180,
        "summary": 40,
        "sentences": 10,
    },
    "careful": {
        "utterance": 30,
        "minimum": 8,
        "preview": 4,
        "preview_interval": 10,
        "review": 30,
        "characters": 260,
        "summary": 60,
        "sentences": 12,
    },
}

ROLLING_SUMMARY_CHOICES = (0, 60, 120, 180, 300)


def normalize_rolling_interval(value):
    if type(value) is not int or (value != 0 and not 30 <= value <= 600):
        raise ValueError("过程小结周期须为30至600秒，0表示关闭")
    return value


def response_policy(
    preset: str, max_wait_s: float | None, backend: str, rolling_summary_s: int | None = None
) -> dict:
    if preset not in {*PRESETS, "custom"}:
        raise ValueError("未知响应偏好")
    if preset == "custom":
        if max_wait_s is None or not 2 <= max_wait_s <= 45:
            raise ValueError("自定语段等待必须为2至45秒")
        values = {
            **PRESETS["balanced"],
            "utterance": max_wait_s,
            "minimum": min(4, max_wait_s),
            "preview": min(3, max_wait_s),
            "review": max(5, max_wait_s),
            "summary": max(20, max_wait_s * 2),
        }
    else:
        values = PRESETS[preset]
    rolling = normalize_rolling_interval(
        rolling_summary_s if rolling_summary_s is not None else 120
    )
    return {
        "preset": preset,
        "backend": backend,
        "max_wait_s": values["utterance"],
        "minimum_s": values["minimum"],
        "preview_s": values["preview"],
        "preview_interval_s": values["preview_interval"],
        "chunk_s": 0.1 if backend == "zipformer" else 1,
        "review_wait_s": values["review"],
        "review_min_chars": values["characters"],
        "summary_wait_s": values["summary"],
        "summary_sentences": values["sentences"],
        "rolling_summary_s": rolling,
        "engine_buffer_s": min(6, values["utterance"])
        if backend == "sensevoice"
        else values["utterance"],
        "note": "等待值控制音频积累；模型执行、排队与网络耗时单独显示。录制中修改需先暂停，继续时生效。",
    }


def apply_response_policy(policy: dict, config: dict, live, quality, pipeline) -> None:
    config["response_policy"] = policy
    config["asr"].update(
        live_min_utterance_s=policy["minimum_s"],
        live_max_utterance_s=policy["max_wait_s"],
        live_preview_s=policy["preview_s"],
        live_preview_interval_s=policy["preview_interval_s"],
        live_chunk_s=policy["chunk_s"],
    )
    if live.recognizer is not None:
        if config["asr"].get("live_backend") == "qwen3":
            live.recognizer.minimum_seconds = policy["minimum_s"]
            live.recognizer.maximum_seconds = policy["max_wait_s"]
            live.recognizer.preview_seconds = policy["preview_s"]
            live.recognizer.preview_interval = policy["preview_interval_s"]
        elif config["asr"].get("live_backend") != "zipformer":
            live.recognizer.backend.buffer_trimming_sec = policy["engine_buffer_s"]
            if live.recognizer.continuous_context:
                live.recognizer.buffer_cap_seconds = policy["engine_buffer_s"]
    config["quality"].update(
        interval_s=policy["review_wait_s"], min_chars=policy["review_min_chars"]
    )
    quality.interval_s = policy["review_wait_s"]
    quality.min_chars = policy["review_min_chars"]
    config["rolling_summary_s"] = policy["rolling_summary_s"]
    pipeline.slow.flush_seconds = policy["summary_wait_s"]
    pipeline.slow.flush_sentences = policy["summary_sentences"]
