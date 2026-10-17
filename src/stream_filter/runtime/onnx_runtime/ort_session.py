import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from stream_filter.decision.calibration import Calibration
from stream_filter.decision.prompt_builder import (
    TokenHelper,
    build_sequence,
    render_options,
)
from stream_filter.runtime.base import DecisionSession

EXPECTED_INPUTS = ["input_ids", "attention_mask", "marker_pos", "marker_mask", "qtype"]


def softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max()
    p = np.exp(z)
    return p / p.sum()


class OrtDecisionSession(DecisionSession):
    """Laya 单图 ONNX 推理会话：encoder + 决策头在同一张图里，
    在 marker 位置读出选项 logits，除以温度后 softmax 得到校准概率。
    """

    def __init__(
        self,
        model_path: str,
        tokenizer_path: str,
        config_path: str,
        max_len: int | None = None,
        head_max_len: int | None = None,
        batch_size: int = 8,
        providers: list[str] | None = None,
        intra_op_num_threads: int = 4,
    ):
        self.model_path = model_path
        self.tokenizer_path = tokenizer_path
        self.config_path = config_path
        self.batch_size = batch_size
        self.providers = providers
        if intra_op_num_threads < 1:
            raise ValueError("推理线程数量必须大于零")
        self.intra_op_num_threads = intra_op_num_threads
        self.session = None
        self.calibration = Calibration(config_path)
        self.max_len = max_len or self.calibration.max_len
        self.head_max_len = head_max_len or self.calibration.head_max_len

    def load(self) -> None:
        so = ort.SessionOptions()
        so.intra_op_num_threads = self.intra_op_num_threads
        so.add_session_config_entry("session.intra_op.allow_spinning", "0")
        so.add_session_config_entry("session.inter_op.allow_spinning", "0")
        self.session = ort.InferenceSession(
            self.model_path,
            sess_options=so,
            providers=self.providers or ["CPUExecutionProvider"],
        )
        input_names = [i.name for i in self.session.get_inputs()]
        if input_names != EXPECTED_INPUTS:
            raise ValueError(
                f"ONNX 图输入 {input_names} 与预期的 {EXPECTED_INPUTS} 不一致，请检查模型文件是否为 laya 单图导出版本"
            )
        # marker 槽位和序列长度按导出图声明处理。
        marker_dim = self.session.get_inputs()[2].shape[1]
        self.marker_slots = int(marker_dim) if isinstance(marker_dim, int) else 20
        seq_dim = self.session.get_inputs()[0].shape[1]
        self.graph_seq_len = int(seq_dim) if isinstance(seq_dim, int) else None
        if self.graph_seq_len and self.max_len > self.graph_seq_len:
            raise ValueError(
                f"max_len 配置 {self.max_len} 超出图的固定序列长度 {self.graph_seq_len}"
            )
        self.output_names = [o.name for o in self.session.get_outputs()]
        self.dynamic_batch = not isinstance(self.session.get_inputs()[0].shape[0], int)
        tokenizer = Tokenizer.from_file(self.tokenizer_path)
        config_sibling = Path(self.tokenizer_path).parent / "tokenizer_config.json"
        self.tok = TokenHelper(tokenizer, str(config_sibling) if config_sibling.exists() else None)
        self._warmup()

    def unload(self) -> None:
        self.session = None

    def predict(self, state, questions: dict[str, dict]) -> dict:
        if self.session is None:
            raise RuntimeError("决策模型尚未加载")
        started = time.perf_counter()
        items = []
        for name, q in questions.items():
            q = dict(q)
            q.setdefault("labels", None)
            ids, markers, k, usage = build_sequence(
                self.tok, state, q, self.max_len, self.head_max_len, with_usage=True
            )
            items.append(
                {"name": name, "q": q, "ids": ids, "markers": markers, "k": k, "usage": usage}
            )

        answers = {}
        # 动态 batch 图合并同一正文的问题；固定 batch=1 图逐题执行。
        chunk_size = self.batch_size if self.dynamic_batch else 1
        for offset in range(0, len(items), chunk_size):
            chunk = items[offset : offset + chunk_size]
            for item, answer in zip(chunk, self._run_chunk(chunk), strict=True):
                answers[item["name"]] = answer
        return {
            "answers": answers,
            "latency_ms": (time.perf_counter() - started) * 1000,
            "prompt_usage": {item["name"]: item["usage"] for item in items},
        }

    def _run_chunk(self, chunk: list[dict]) -> list[dict]:
        batch = len(chunk)
        seq_len = self.graph_seq_len or max(len(item["ids"]) for item in chunk)
        marker_count = self.marker_slots
        for item in chunk:
            if len(item["markers"]) > marker_count:
                raise ValueError(
                    f"问题选项数 {len(item['markers'])} 超出图的 marker 槽位 {marker_count}，"
                    "请减少选项或换用动态维度的导出"
                )

        input_ids = np.full((batch, seq_len), self._pad_id(), dtype=np.int64)
        attention_mask = np.zeros((batch, seq_len), dtype=np.int64)
        marker_pos = np.zeros((batch, marker_count), dtype=np.int64)
        marker_mask = np.zeros((batch, marker_count), dtype=bool)
        qtype = np.zeros((batch,), dtype=np.int64)

        for row, item in enumerate(chunk):
            ids = item["ids"]
            input_ids[row, : len(ids)] = ids
            attention_mask[row, : len(ids)] = 1
            markers = item["markers"]
            marker_pos[row, : len(markers)] = markers
            marker_mask[row, : len(markers)] = True
            qtype[row] = {"choice": 0, "score": 1, "noul": 2}[item["q"]["t"]]

        feeds = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
            "marker_pos": marker_pos,
            "marker_mask": marker_mask,
            "qtype": qtype,
        }
        outputs = self.session.run(self.output_names, feeds)
        logits = outputs[0]
        if not np.all(np.isfinite(logits)):
            raise FloatingPointError("ONNX 输出包含非有限值，检查量化模型与输入是否匹配")

        results = []
        for row, item in enumerate(chunk):
            k = item["k"]
            scale = self.calibration.scale_for(qtype[row], k)
            p = softmax(logits[row, :k] / scale)
            results.append(self._to_answer(item, p))
        return results

    def _to_answer(self, item: dict, p: np.ndarray) -> dict:
        q, k = item["q"], item["k"]
        probs = [round(float(v), 4) for v in p]
        confidence = round(float(np.clip(np.max(p[:k]), 0.0, 1.0)), 4)
        if q["t"] == "choice":
            labels = list(q["crit"].keys())
            answer = labels[int(np.argmax(p))]
        elif q["t"] == "score":
            answer = round(float((np.arange(k) * p).sum()), 4)
        else:
            answer = round(float(p[1]), 4)
            confidence = round(float(max(p[1], 1 - p[1])), 4)
        return {
            "answer": answer,
            "probabilities": probs,
            "confidence": confidence,
            "options": render_options(q),
        }

    def _pad_id(self) -> int:
        pad = self.tok.pad_id
        return pad if pad is not None else 0

    def _warmup(self) -> None:
        state = {"body": "warmup"}
        questions = {"w": {"t": "noul", "ins": "is this a warmup?", "crit": None, "labels": None}}
        self.predict(state, questions)
