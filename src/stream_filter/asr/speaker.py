import threading

import numpy as np
import sherpa_onnx

# 余弦相似度达到该值认定为同一说话人；CAM++ 同讲者段间基线约 0.8，
# 不同讲者通常低于 0.4，0.6 是两侧都留有余量的起点
DEFAULT_MATCH_THRESHOLD = 0.6

# 短于该秒数的句子不提取向量：样本太少导致向量不稳定，容易误分新说话人
MIN_LABEL_SECONDS = 1.0

SAMPLE_RATE = 16000


class SpeakerLabeler:
    """句级说话人标注：CAM++ 向量提取 + 与本场已见说话人的余弦相似度匹配。

    标注按句子发生：句子完结时传入该句 PCM（16kHz 单声道 float32），
    返回稳定递增的说话人序号（从 1 开始）。同一会议内保持编号连续，
    新会议调用 reset() 清空已登记的说话人。
    """

    def __init__(self, model_path: str, threshold: float = DEFAULT_MATCH_THRESHOLD):
        if not 0 < threshold < 1:
            raise ValueError("说话人匹配阈值必须在0到1之间")
        self.extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
            config=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model_path), num_threads=2)
        )
        self.threshold = threshold
        self.profiles: list[np.ndarray] = []
        self._lock = threading.Lock()

    def label(self, pcm: np.ndarray) -> int | None:
        if pcm.dtype != np.float32:
            raise ValueError("说话人标注只接受float32 PCM")
        seconds = len(pcm) / SAMPLE_RATE
        if seconds < MIN_LABEL_SECONDS:
            return None
        embedding = np.asarray(self._compute(pcm), dtype=np.float32)
        norm = float(np.linalg.norm(embedding))
        if norm <= 0:
            return None
        embedding = embedding / norm
        with self._lock:
            if self.profiles:
                matrix = np.stack(self.profiles)
                similarities = matrix @ embedding
                best = int(np.argmax(similarities))
                if similarities[best] >= self.threshold:
                    self.profiles[best] = self.profiles[best] + embedding
                    self.profiles[best] /= np.linalg.norm(self.profiles[best])
                    return best + 1
            self.profiles.append(embedding)
            return len(self.profiles)

    def _compute(self, pcm: np.ndarray) -> list[float]:
        stream = self.extractor.create_stream()
        stream.accept_waveform(SAMPLE_RATE, pcm)
        stream.input_finished()
        return self.extractor.compute(stream)

    def reset(self) -> None:
        with self._lock:
            self.profiles = []
