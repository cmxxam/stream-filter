import asyncio
import ipaddress
import socket
import tarfile
from collections.abc import Callable
from pathlib import Path

import httpx

SENSEVOICE_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2"
)

# hf 条目的文件由 huggingface_hub 从固定公网仓库拉取，不经本模块直接发请求
CATALOG = {
    "zipformer": {
        "name": "Zipformer 中英文实时识别（约200MB）",
        "role": "engine",
        "kind": "huggingface",
        "repo": "csukuangfj/sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20",
        "revision": "98590b7ed6443e77b714204da2757d75e1a642f4",
        "target": "models/asr/zipformer",
        "files": [
            (name, name)
            for name in (
                "encoder-epoch-99-avg-1.int8.onnx",
                "decoder-epoch-99-avg-1.onnx",
                "joiner-epoch-99-avg-1.int8.onnx",
                "tokens.txt",
                "bpe.vocab",
            )
        ],
        "required_files": [
            "encoder-epoch-99-avg-1.int8.onnx",
            "decoder-epoch-99-avg-1.onnx",
            "joiner-epoch-99-avg-1.int8.onnx",
            "tokens.txt",
            "bpe.vocab",
        ],
    },
    "qwen3-mlx-recheck": {
        "name": "Qwen3-ASR 增强录音对照（1.7B，Apple加速，约2.5GB）",
        "role": "engine",
        "kind": "huggingface",
        "repo": "mlx-community/Qwen3-ASR-1.7B-8bit",
        "revision": "a8379a2e2f9e313c9292cdf1af4055ab56d50d55",
        "target": "models/asr/qwen3-mlx-1.7b-8bit",
        "files": [
            (name, name)
            for name in (
                "config.json",
                "model.safetensors",
                "model.safetensors.index.json",
                "preprocessor_config.json",
                "generation_config.json",
                "vocab.json",
                "merges.txt",
                "chat_template.json",
                "tokenizer_config.json",
            )
        ],
        "required_files": [
            "config.json",
            "model.safetensors",
            "vocab.json",
            "merges.txt",
            "tokenizer_config.json",
        ],
    },
    "qwen3-recheck": {
        "name": "Qwen3-ASR 增强录音对照（1.7B，ONNX，约2.4GB）",
        "role": "engine",
        "kind": "huggingface",
        "repo": "thieunv-asilla/sherpa-onnx-qwen3-asr-1.7B-int8",
        "revision": "69eb686fd94a4a865bb5340a3d6ac0d7f1fec0d5",
        "target": "models/asr/qwen3-1.7b",
        "files": [
            (name, name)
            for name in (
                "conv_frontend.onnx",
                "encoder.int8.onnx",
                "decoder.int8.onnx",
                "tokenizer/vocab.json",
                "tokenizer/merges.txt",
                "tokenizer/tokenizer_config.json",
            )
        ],
        "required_files": [
            "conv_frontend.onnx",
            "encoder.int8.onnx",
            "decoder.int8.onnx",
            "tokenizer/vocab.json",
            "tokenizer/merges.txt",
            "tokenizer/tokenizer_config.json",
        ],
    },
    "qwen3-mlx": {
        "name": "Qwen3-ASR 上下文识别（Apple加速，约1GB）",
        "role": "engine",
        "kind": "huggingface",
        "repo": "mlx-community/Qwen3-ASR-0.6B-8bit",
        "revision": "89e96d92ba34aca20b3e29fb10cc284097d1219f",
        "target": "models/asr/qwen3-mlx",
        "files": [
            (name, name)
            for name in (
                "config.json",
                "model.safetensors",
                "model.safetensors.index.json",
                "preprocessor_config.json",
                "generation_config.json",
                "vocab.json",
                "merges.txt",
                "chat_template.json",
                "tokenizer_config.json",
            )
        ],
        "required_files": [
            "config.json",
            "model.safetensors",
            "vocab.json",
            "merges.txt",
            "tokenizer_config.json",
        ],
    },
    "qwen3": {
        "name": "Qwen3-ASR 上下文识别（int8，约1GB）",
        "role": "engine",
        "kind": "tar",
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25.tar.bz2",
        "target": "models/asr/qwen3",
        "required_files": [
            "conv_frontend.onnx",
            "encoder.int8.onnx",
            "decoder.int8.onnx",
            "tokenizer/vocab.json",
            "tokenizer/merges.txt",
            "tokenizer/tokenizer_config.json",
        ],
        "strip_levels": 1,
    },
    "sensevoice": {
        "name": "SenseVoice 中文识别模型（int8，约 229MB）",
        "role": "engine",
        "kind": "tar",
        "url": SENSEVOICE_URL,
        "target": "models/asr/sensevoice",
        "required_files": ["model.int8.onnx", "tokens.txt"],
        "strip_levels": 1,
    },
    "faster-whisper-small": {
        "name": "Whisper small 多语种识别（int8，约 460MB）",
        "role": "engine",
        "kind": "huggingface",
        "repo": "Systran/faster-whisper-small",
        "target": "models/asr/whisper-small",
        "files": [
            ("model.bin", "model.bin"),
            ("config.json", "config.json"),
            ("tokenizer.json", "tokenizer.json"),
            ("vocabulary.txt", "vocabulary.txt"),
        ],
        "required_files": ["model.bin", "tokenizer.json"],
    },
    "campplus": {
        "name": "CAM++ 说话人标注（28MB，逐句区分说话人）",
        "role": "auxiliary",
        "kind": "file",
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx",
        "filename": "campplus.onnx",
        "target": "models/asr/campplus",
        "required_files": ["campplus.onnx"],
    },
    "laya-fp16": {
        "name": "Laya 决策模型 fp16（默认变体）",
        "role": "engine",
        "kind": "huggingface",
        "repo": "mizchi/laya-multilingual-onnx",
        "target": "models/fp16",
        "files": [
            ("model.onnx", "model.onnx"),
            ("rl_agent_config.json", "rl_agent_config.json"),
            ("tokenizer/tokenizer.json", "tokenizer.json"),
            ("tokenizer/tokenizer_config.json", "tokenizer_config.json"),
        ],
        "required_files": ["model.onnx", "tokenizer.json", "rl_agent_config.json"],
    },
    "laya-int8": {
        "name": "Laya 决策模型 int8（定长序列备选）",
        "role": "engine",
        "kind": "huggingface",
        "repo": "Sharjeelbaig/laya-multilingual-onnx-int8",
        "target": "models/int8",
        "files": [
            ("model.onnx", "model.onnx"),
            ("rl_agent_config.json", "rl_agent_config.json"),
            ("tokenizer/tokenizer.json", "tokenizer.json"),
            ("tokenizer/tokenizer_config.json", "tokenizer_config.json"),
        ],
        "required_files": ["model.onnx", "tokenizer.json", "rl_agent_config.json"],
    },
}


def assert_public_http_url(
    url: str,
    *,
    allow_loopback: bool = False,
    allow_address: Callable[[ipaddress.IPv4Address | ipaddress.IPv6Address], bool] | None = None,
) -> None:
    """服务端对外请求前的统一校验：仅 http/https，且主机必须是公网地址。

    allow_loopback=True 时放行本机回环地址（本机 Ollama 等本地服务），
    其余私网、链路本地与保留地址仍然拒绝。
    平台入口可显式注入额外地址策略；未注入时保持原有严格规则。
    """
    parsed = httpx.URL(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"仅允许 http/https 地址: {url}")
    host = parsed.host
    if not host:
        raise ValueError(f"地址缺少主机名: {url}")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if allow_loopback and address.is_loopback:
            continue
        if allow_address is not None and allow_address(address):
            continue
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_reserved
            or address.is_multicast
            or address.is_unspecified
        ):
            raise ValueError(f"地址主机 {host} 不是公网地址，已拒绝请求")


class ModelStore:
    """软件内模型下载：单任务串行，进度可查询，失败就地报错不留半成品。

    search_roots 依次查找已安装模型（打包环境包内只读资源在前、用户目录在后），
    下载一律写入 download_root（打包环境必须是包外可写目录）。
    models_directory 可显式指定模型目录本身，其已安装模型优先于 search_roots。
    """

    def __init__(
        self,
        search_roots: list[Path],
        download_root: Path,
        *,
        models_directory: Path | None = None,
        url_validator: Callable[[str], None] | None = None,
        download_preflight: Callable[[Path], None] | None = None,
    ):
        self.search_roots = search_roots
        self.download_root = download_root
        self.models_directory = models_directory or download_root / "models"
        self._custom_directory = models_directory is not None
        self._validate_url = url_validator or assert_public_http_url
        self._download_preflight = download_preflight
        self.task: asyncio.Task | None = None
        self.progress: dict = {
            "model": None,
            "state": "idle",
            "percent": 0,
            "downloaded_bytes": 0,
            "total_bytes": None,
            "error": None,
        }

    def _download_target(self, model_id: str) -> Path:
        relative = Path(CATALOG[model_id]["target"])
        if self._custom_directory:
            return self.models_directory / relative.relative_to("models")
        return self.download_root / relative

    def _candidates(self, model_id: str):
        if self._custom_directory:
            yield self._download_target(model_id)
        for root in self.search_roots:
            yield root / CATALOG[model_id]["target"]

    def target_for(self, model_id: str) -> Path:
        for target in self._candidates(model_id):
            if all((target / name).is_file() for name in CATALOG[model_id]["required_files"]):
                return target
        return self._download_target(model_id)

    def installed(self, model_id: str) -> bool:
        required = CATALOG[model_id]["required_files"]
        return any(
            all((target / name).is_file() for name in required)
            for target in self._candidates(model_id)
        )

    def catalog(self) -> list[dict]:
        return [
            {
                "id": model_id,
                "name": entry["name"],
                "role": entry["role"],
                "kind": entry["kind"],
                "installed": self.installed(model_id),
                "target": entry["target"],
            }
            for model_id, entry in CATALOG.items()
        ]

    def _report(self, **fields):
        self.progress.update(fields)

    def _download_tar(self, entry: dict, target: Path):
        self._validate_url(entry["url"])
        target.mkdir(parents=True, exist_ok=True)
        partial = target / "download.tar.bz2.part"
        try:
            with httpx.stream("GET", entry["url"], timeout=60, follow_redirects=True) as response:
                response.raise_for_status()
                total = int(response.headers.get("content-length", 0)) or None
                downloaded = 0
                with open(partial, "wb") as writer:
                    for chunk in response.iter_bytes(1024 * 512):
                        writer.write(chunk)
                        downloaded += len(chunk)
                        self._report(
                            downloaded_bytes=downloaded,
                            total_bytes=total,
                            percent=round(downloaded * 100 / total) if total else 0,
                        )
            self._extract_tar(partial, target, entry["strip_levels"])
        finally:
            partial.unlink(missing_ok=True)

    def _download_file(self, entry: dict, target: Path):
        self._validate_url(entry["url"])
        # Path.name 只保留最后一段文件名，目录分量与 .. 在这里被剥掉
        safe_name = Path(entry["filename"]).name
        if safe_name in {"", ".", ".."}:
            raise ValueError(f"模型文件名不安全: {entry['filename']}")
        target.mkdir(parents=True, exist_ok=True)
        partial = target / (safe_name + ".part")
        final = target / safe_name
        try:
            with httpx.stream("GET", entry["url"], timeout=60, follow_redirects=True) as response:
                response.raise_for_status()
                total = int(response.headers.get("content-length", 0)) or None
                downloaded = 0
                with open(partial, "wb") as writer:
                    for chunk in response.iter_bytes(1024 * 512):
                        writer.write(chunk)
                        downloaded += len(chunk)
                        self._report(
                            downloaded_bytes=downloaded,
                            total_bytes=total,
                            percent=round(downloaded * 100 / total) if total else 0,
                        )
            partial.replace(final)
        finally:
            partial.unlink(missing_ok=True)

    def _extract_tar(self, archive: Path, target: Path, strip_levels: int):
        with tarfile.open(archive, "r:bz2") as tar:
            resolved_root = target.resolve()
            members = []
            for member in tar.getmembers():
                parts = Path(member.name).parts
                if len(parts) <= strip_levels:
                    continue
                relative = Path(*parts[strip_levels:])
                if not (resolved_root / relative).resolve().is_relative_to(resolved_root):
                    raise ValueError(f"压缩包内路径越界: {member.name}")
                member.name = str(relative)
                members.append(member)
            tar.extractall(target, members=members, filter="data")

    def _download_huggingface(self, entry: dict, target: Path):
        from huggingface_hub import hf_hub_download

        target.mkdir(parents=True, exist_ok=True)
        total = len(entry["files"])
        for index, (remote, local) in enumerate(entry["files"], start=1):
            downloaded = Path(
                hf_hub_download(
                    repo_id=entry["repo"],
                    filename=remote,
                    revision=entry.get("revision"),
                    local_dir=target,
                )
            )
            if downloaded != target / local:
                (target / local).parent.mkdir(parents=True, exist_ok=True)
                downloaded.replace(target / local)
            self._report(
                percent=round(index * 100 / total), downloaded_bytes=index, total_bytes=total
            )

    def _install(self, model_id: str):
        if self._download_preflight is not None:
            self._download_preflight(self.models_directory)
        entry = CATALOG[model_id]
        target = self.target_for(model_id)
        if entry["kind"] == "tar":
            self._download_tar(entry, target)
        elif entry["kind"] == "file":
            self._download_file(entry, target)
        else:
            self._download_huggingface(entry, target)
        missing = [name for name in entry["required_files"] if not (target / name).is_file()]
        if missing:
            raise RuntimeError(f"下载完成但缺少文件: {', '.join(missing)}")

    async def download(self, model_id: str) -> dict:
        if model_id not in CATALOG:
            raise KeyError(model_id)
        if self.installed(model_id):
            return {"model": model_id, "state": "already_installed"}
        if self.task is not None and not self.task.done():
            raise RuntimeError("已有模型正在下载")

        async def run():
            self._report(
                model=model_id,
                state="downloading",
                percent=0,
                downloaded_bytes=0,
                total_bytes=None,
                error=None,
            )
            try:
                await asyncio.to_thread(self._install, model_id)
            except Exception as error:  # noqa: BLE001 - 进度里如实呈现失败原因
                self._report(state="error", error=str(error))
                raise
            self._report(state="done", percent=100)
            return model_id

        self.task = asyncio.create_task(run())
        return {"model": model_id, "state": "started"}

    async def wait(self):
        if self.task is not None:
            await self.task
