from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class AsrEvent:
    """ASR 输出事件的统一表示。kind=line 是已提交的稳定句，kind=partial 是未稳定的中间结果。"""

    kind: str
    text: str
    start: float | None = None
    end: float | None = None
    final_sentence: bool = False
    media_id: str | None = None
    asr_batch_ms: float | None = None
    recognition: dict | None = None
    audio_ref: dict | None = None
    speaker: int | None = None


class AsrSource(ABC):
    """音频源接口：麦克风、音频文件、回放采集都实现它。"""

    @abstractmethod
    def chunks_async(self):
        """异步产出 PCM int16 单声道 16kHz 的字节块。"""

    @abstractmethod
    def close(self) -> None:
        """释放音频资源。"""
