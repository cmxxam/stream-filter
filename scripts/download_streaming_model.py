from huggingface_hub import snapshot_download


def main():
    path = snapshot_download(
        "mlx-community/whisper-small-mlx",
        allow_patterns=["config.json", "weights.safetensors", "weights.npz"],
    )
    print(path)


if __name__ == "__main__":
    main()
