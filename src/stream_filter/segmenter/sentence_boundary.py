import re

# 中文句读 + 英文句读。逗号与顿号不算句边界，但连续两个逗号分句过长的场景交给缓冲器处理。
SENTENCE_ENDINGS = "。！？；!?;"

_BOUNDARY_RE = re.compile(r"[。！？；!?;]+")
_ELLIPSIS_RE = re.compile(r"[，,、]\s*$")


def has_sentence_ending(text: str) -> bool:
    """句尾是否有终止标点。ASR 输出常缺标点，此时靠长度与超时兜底。"""
    return bool(text) and text.rstrip()[-1] in SENTENCE_ENDINGS


def split_sentences(text: str) -> list[str]:
    """按终止标点切分，保留标点。结尾不完整的残余作为最后一段返回。"""
    parts = []
    start = 0
    for match in _BOUNDARY_RE.finditer(text):
        end = match.end()
        parts.append(text[start:end])
        start = end
    if start < len(text):
        parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def trailing_partial(text: str) -> bool:
    """结尾是否停在逗号类停顿上，这类残余通常下一拍会续上。"""
    return bool(_ELLIPSIS_RE.search(text.rstrip()))
