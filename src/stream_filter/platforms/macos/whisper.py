from huggingface_hub import snapshot_download
from whisperlivekit.local_agreement.backends import MLXWhisper


def model_directory(config: dict):
    return config.get("mlx_model_dir") or snapshot_download(
        "mlx-community/whisper-small-mlx",
        local_files_only=True,
        allow_patterns=["config.json", "weights.safetensors", "weights.npz"],
    )


class AppleWhisperASR(MLXWhisper):
    domain_prompt = ""

    def load_model(self, model_size=None, cache_dir=None, model_dir=None):
        import mlx.core as mx

        mx.set_cache_limit(64 * 1024 * 1024)
        return super().load_model(model_size, cache_dir, model_dir)

    def transcribe(self, audio, init_prompt=""):
        result = self.model(
            audio,
            language=self.original_language,
            initial_prompt=" ".join(filter(None, (self.domain_prompt, init_prompt))),
            word_timestamps=True,
            condition_on_previous_text=False,
            temperature=0.0,
            hallucination_silence_threshold=1.0,
            path_or_hf_repo=self.model_size_or_path,
        )
        return result["segments"]
