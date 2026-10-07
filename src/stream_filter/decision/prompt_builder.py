import json

MASK_STR = "[MASK]"
MAX_OPTION_TOKENS = 48
DEFAULT_SPECIALS = {
    "cls_token": "[CLS]",
    "sep_token": "[SEP]",
    "mask_token": "[MASK]",
    "pad_token": "[PAD]",
}


def serialize_state(state: str | dict | list) -> str:
    if isinstance(state, str):
        return state
    return json.dumps(state, ensure_ascii=False)


def render_criterion(value) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(", ", ": "), default=str)


def resolve_noul_labels(labels: dict | None) -> tuple[str, str]:
    labels = labels or {"false": "false", "true": "true"}
    if set(labels) != {"false", "true"}:
        raise ValueError("noul labels 必须且只能包含 false 和 true 两个键")
    false_label, true_label = labels["false"].strip(), labels["true"].strip()
    if not false_label or not true_label or false_label == true_label:
        raise ValueError("noul 的 false/true 标签必须是非空且不同的字符串")
    return false_label, true_label


def render_options(q: dict) -> list[str]:
    """渲染各选项文本。noul 的语义顺序固定为 [false, true]。"""
    t, crit = q["t"], q.get("crit")
    if t != "noul" and q.get("labels") is not None:
        raise ValueError("labels 只支持 noul 类型的问题")
    if t == "choice":
        if not isinstance(crit, dict) or not crit:
            raise ValueError("choice 问题需要非空的 criteria 字典")
        return [
            str(k) if v is None or v == "" else f"{k}: {render_criterion(v)}"
            for k, v in crit.items()
        ]
    if t == "score":
        if not isinstance(crit, (list, tuple)) or len(crit) < 2:
            raise ValueError("score 问题需要至少两级的 criteria 量表")
        return [f"level {i}: {render_criterion(c)}" for i, c in enumerate(crit)]
    crit = crit or {}
    false_label, true_label = resolve_noul_labels(q.get("labels"))
    false_crit, true_crit = crit.get("false"), crit.get("true")
    return [
        false_label
        + ": "
        + (
            render_criterion(false_crit)
            if false_crit not in (None, "")
            else "no, the statement does not hold"
        ),
        true_label
        + ": "
        + (
            render_criterion(true_crit)
            if true_crit not in (None, "")
            else "yes, the statement holds"
        ),
    ]


class TokenHelper:
    """tokenizers 库没有 mask_token 一类的属性，这里集中解析特殊 token。

    不同导出使用的词表风格不同（BERT 风格 [CLS]/[SEP] 或 Gemma 风格 <bos>/<eos>），
    以 tokenizer_config.json 里的映射为准，缺省回退到 BERT 风格。
    """

    def __init__(self, tokenizer, tokenizer_config_path: str | None = None):
        self.tok = tokenizer
        names = dict(DEFAULT_SPECIALS)
        if tokenizer_config_path:
            with open(tokenizer_config_path, encoding="utf-8") as f:
                raw = json.load(f)
            for key, _default in DEFAULT_SPECIALS.items():
                value = raw.get(key)
                if isinstance(value, str):
                    names[key] = value
        self.mask_str = names["mask_token"]
        self.cls_id = self._id(names["cls_token"])
        self.sep_id = self._id(names["sep_token"])
        self.mask_id = self._id(names["mask_token"])
        self.pad_id = self._id(names["pad_token"])
        if None in (self.cls_id, self.sep_id, self.mask_id):
            raise ValueError(
                "tokenizer 缺少 cls/sep/mask 特殊 token（%s），无法构造 Laya 输入"
                % {k: self._id(v) for k, v in names.items()}
            )

    def _id(self, token: str) -> int | None:
        return self.tok.token_to_id(token)

    def encode(self, text: str) -> list[int]:
        return self.tok.encode(text.replace(self.mask_str, " "), add_special_tokens=False).ids


def build_prefix(tok: TokenHelper, q: dict, head_max_len: int) -> tuple[list[int], list[int]]:
    """构造问题前缀：[CLS] + 问题文本 + [SEP] + 各选项片段，返回序列与 marker 位置。

    marker 是每个选项片段开头的 [MASK] token 位置，模型在这些位置输出选项 logits。
    """
    opts = render_options(q)
    head_ids = tok.encode("{} question: {}".format(q["t"], str(q["ins"])))
    opt_ids = [[tok.mask_id] + tok.encode(" " + opt)[:MAX_OPTION_TOKENS] for opt in opts]
    opt_budget = head_max_len - sum(len(o) for o in opt_ids)
    if opt_budget < 16:
        per = max(4, (head_max_len - 16) // max(1, len(opt_ids)))
        opt_ids = [o[:per] for o in opt_ids]
        opt_budget = head_max_len - sum(len(o) for o in opt_ids)
    head_ids = head_ids[: max(8, opt_budget)]

    ids = [tok.cls_id] + head_ids + [tok.sep_id]
    markers = []
    for o in opt_ids:
        markers.append(len(ids))
        ids.extend(o)
    ids.append(tok.sep_id)
    return ids, markers


def finish_sequence(
    tok: TokenHelper, prefix: list[int], markers: list[int], state_ids: list[int], max_len: int
) -> tuple[list[int], list[int]]:
    """拼上 state tokens 并截断到 max_len，丢弃越界的 marker。"""
    room = max(0, max_len - len(prefix) - 1)
    kept = state_ids[:room]
    ids = (list(prefix) + kept + [tok.sep_id])[:max_len]
    return ids, [m for m in markers if m < max_len]


def build_sequence(
    tok: TokenHelper, state, q: dict, max_len: int, head_max_len: int
) -> tuple[list[int], list[int], int]:
    prefix, markers = build_prefix(tok, q, head_max_len)
    state_ids = tok.encode(serialize_state(state))
    ids, markers = finish_sequence(tok, prefix, markers, state_ids, max_len)
    if not markers:
        raise ValueError("问题选项数过多，token 预算内放不下任何一个选项")
    return ids, markers, len(render_options(q))
