import numpy as np


def load_model(directory):
    import mlx.core as mx
    from mlx_audio.stt.utils import load_model as load_mlx_model

    mx.set_cache_limit(64 * 1024 * 1024)
    return load_mlx_model(str(directory))


def generate(recognizer, audio, *, language, hint):
    result = recognizer.generate(
        np.asarray(audio, dtype=np.float32),
        language=language,
        system_prompt=hint,
        max_tokens=512,
        temperature=0.0,
    )
    if result.generation_tokens >= 512:
        raise RuntimeError("识别输出达到长度上限，音频已保留，请缩短识别语段")
    return result
