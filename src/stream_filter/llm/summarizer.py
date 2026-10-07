from stream_filter.filter.buffers import KeptSegment
from stream_filter.llm.api_adapter import ApiAdapter
from stream_filter.llm.local_model import OllamaAdapter

SYSTEM_PROMPT = (
    "你是会议与课程录音的实时摘要助手。输入是经过语义过滤后保留的发言片段，"
    "按话题标注、可能带行动项标记。请输出紧凑的中文纪要，格式固定为两段：\n"
    "【要点】按话题归纳，每条一行，保留具体数字、名称与结论；\n"
    "【行动项】列出带执行内容的条目，没有就写“无”。\n"
    "不要复述原文，不要添加输入中没有的信息。"
)


class Summarizer:
    """摘要生成调度：把慢速缓冲区刷出的保留句压缩成结构化纪要。"""

    def __init__(self, config: dict):
        llm = config["llm"]
        self.provider = llm["provider"]
        if self.provider == "api":
            self.backend = ApiAdapter(llm["api"])
        elif self.provider == "ollama":
            self.backend = OllamaAdapter(llm["ollama"])
        else:
            raise ValueError(f"未知的 LLM provider: {self.provider}（可选 api / ollama）")
        self.max_chars = llm.get("summary_max_chars", 1200)
        self.history_chars = config["filter"].get("history_tokens", 2400)

    def summarize(self, segments: list[KeptSegment]) -> str:
        if not segments:
            raise ValueError("空片段列表，没有可摘要的内容")
        lines = []
        budget = self.history_chars
        for seg in reversed(segments):
            line = "[{}]{} {}".format(seg.topic, "[行动项]" if seg.action_item else "", seg.text)
            if budget - len(line) < 0 and lines:
                break
            lines.append(line)
            budget -= len(line)
        ordered = list(reversed(lines))
        return self.backend.chat(SYSTEM_PROMPT, "\n".join(ordered), self.max_chars)
