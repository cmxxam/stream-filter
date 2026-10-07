from collections import Counter

_CJK_EXTRA = str.maketrans("", "", "，。！？；：、的了吗呢吧啊哦呀嗯")


def _bigrams(text: str) -> Counter:
    cleaned = text.translate(_CJK_EXTRA)
    return Counter(cleaned[i : i + 2] for i in range(len(cleaned) - 1))


def coherence(previous: str, current: str) -> float:
    """相邻文本的词汇连贯度：字符 bigram 的 Jaccard 相似度。

    虚词与标点先剔除，避免"的了吗"一类高频字把不相关的句子粘在一起。
    值域 [0, 1]，低于阈值时说明话题跳变，优先在这里切分。
    """
    a, b = _bigrams(previous), _bigrams(current)
    if not a or not b:
        return 0.0
    intersection = sum((a & b).values())
    union = sum((a | b).values())
    return intersection / union if union else 0.0
