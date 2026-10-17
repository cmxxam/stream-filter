import unicodedata

from opencc import OpenCC

from stream_filter.asr.online import FunAsrStream, GroqTranscriber

_simplifier = OpenCC("t2s")


def normalize_text(text: str) -> str:
    """比较口径：繁体转简体，NFKC 折叠全角与上标形态，只留文字与数字，拉丁转小写。"""
    converted = _simplifier.convert(text)
    folded = unicodedata.normalize("NFKC", converted)
    return "".join(
        char.lower()
        for char in folded
        if unicodedata.category(char).startswith("L")
        or unicodedata.category(char) in {"Nd", "Nl", "No"}
    )


def texts_agree(local: str, cloud: str) -> bool:
    left, right = normalize_text(local), normalize_text(cloud)
    if not left or not right:
        # 云端对非空原句返回空结果属于无效复核，不视为一致
        return False
    return left == right


class FunAsrCloud:
    """整段已录句子音频按最快速度发给同协议云端服务，不模拟实时节奏。"""

    def __init__(self, settings: dict):
        stream = FunAsrStream(settings)
        self.settings = stream.settings
        self.engine = stream.settings.model

    async def transcribe(self, pcm: bytes, scene: dict) -> tuple[str, float]:
        stream = FunAsrStream(self.settings.model_dump())
        collected: list[str] = []

        async def on_sentence(value):
            if value.final:
                collected.append(value.text)

        async def chunks():
            yield pcm

        await stream.run(chunks(), lambda: scene, on_sentence, _ignore_progress, pace=False)
        billed = float(stream.billed_seconds)
        return " ".join(collected), billed


async def _ignore_progress(_seconds):
    return None


class GroqCloud:
    """OpenAI 兼容分段转写通道：一次请求完成整段句子的复核。"""

    def __init__(self, settings: dict):
        self.settings = dict(settings)

    @property
    def engine(self) -> str:
        return self.settings.get("model", "whisper-large-v3-turbo")

    async def transcribe(self, pcm: bytes, scene: dict) -> tuple[str, float]:
        rows = await GroqTranscriber(**self.settings).transcribe(pcm, scene)
        return " ".join(row.text.strip() for row in rows), len(pcm) / 32000


class AsrHybridVerifier:
    """抽样决策与云端转写通道；分歧修订与人改优先逻辑在监听会话里执行。"""

    def __init__(self, config: dict, asr_config: dict):
        self.mode = config.get("mode", "verify")
        if self.mode not in {"verify", "share"}:
            raise ValueError("asr_hybrid.mode 只支持 verify 或 share；不用混合识别时设为 off")
        self.provider = config.get("provider", "")
        self.interval = max(1, int(config.get("sample_interval", 10)))
        self.always = config.get("sample_always", "digits")
        if self.always not in {"digits", "terms", "both", "none"}:
            raise ValueError("asr_hybrid.sample_always 只支持 digits、terms、both 或 none")
        self.asr_config = asr_config

    @property
    def cloud(self):
        provider = self.provider or self.asr_config.get("online_provider", "local")
        if provider == "fun-asr":
            return FunAsrCloud(self.asr_config.get("fun_asr", {}))
        if provider == "groq":
            return GroqCloud(self.asr_config.get("groq", {}))
        raise ValueError(
            "识别混合复核需要云端语音服务：请配置 asr_hybrid.provider 或 asr.online_provider"
        )

    def should_verify(self, index: int, text: str, terms) -> bool:
        if self.mode == "share":
            return True
        if index % self.interval == 0:
            return True
        if self.always in {"digits", "both"} and any(char.isdigit() for char in text):
            return True
        if self.always in {"terms", "both"} and any(term and term in text for term in terms):
            return True
        return False

    async def transcribe(self, pcm: bytes, scene: dict) -> tuple[str, float]:
        return await self.cloud.transcribe(pcm, scene)
