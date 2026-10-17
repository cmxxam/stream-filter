import re

from pydantic import BaseModel, Field, HttpUrl


def recognition_context(focus: str, terminology: str, version: int = 0) -> dict:
    focus, terminology = focus.strip(), terminology.strip()
    if len(focus) + len(terminology) > 600:
        raise ValueError("识别背景与术语合计最多600字，请保留本次主题和关键名词")
    terms = list(
        dict.fromkeys(
            word.strip() for word in re.split(r"[,，、;；\n]+", terminology) if word.strip()
        )
    )
    return {"focus": focus, "terms": terms, "version": version}


def effective_recognition_context(config: dict) -> dict:
    current = config.get("recognition_context", recognition_context("", ""))
    return recognition_context(
        current["focus"],
        ",".join(dict.fromkeys([*current["terms"], *config.get("learned_terms", [])])),
        current["version"],
    )


class ConfirmedTerm(BaseModel):
    original: str = Field(min_length=2, max_length=100)
    canonical: str = Field(min_length=2, max_length=100)
    reason: str = Field(min_length=1, max_length=800)
    evidence_url: HttpUrl | None = None
    source_ids: list[int] = Field(min_length=1)


def confirmed_terms(sentences: list[dict]) -> list[dict]:
    terms = {}
    for sentence in sentences:
        if sentence.get("deleted"):
            continue
        for note in sentence.get("annotations", []):
            if note.get("status") != "confirmed":
                continue
            term = ConfirmedTerm.model_validate({**note, "source_ids": [sentence["source_id"]]})
            if term.original == term.canonical or term.original not in sentence["text"]:
                raise ValueError("已确认术语必须对应实际ASR错词")
            existing = terms.get(term.original)
            if existing and existing["canonical"] != term.canonical:
                raise ValueError(f"术语“{term.original}”存在互相冲突的确认结果")
            if existing:
                existing["source_ids"].append(sentence["source_id"])
            else:
                terms[term.original] = term.model_dump(mode="json")
    for term in terms.values():
        if any(original in term["canonical"] for original in terms):
            raise ValueError("术语确认结果包含其他待替换错词，请直接填写最终名称")
    return list(terms.values())


def normalize_terms(text: str, terms: list[dict]) -> str:
    replacements = {term["original"]: term["canonical"] for term in terms}
    if not replacements:
        return text
    pattern = "|".join(re.escape(word) for word in sorted(replacements, key=len, reverse=True))
    return re.sub(pattern, lambda match: replacements[match.group()], text)


def source_reading(sentence: dict, terms: list[dict]) -> str:
    text = sentence.get("revised") if sentence.get("revised") is not None else sentence["text"]
    # 人工逐句修订优先，未修改的原稿使用对应来源已确认的术语。
    if sentence.get("revised") is not None:
        return text
    return normalize_terms(
        text, [term for term in terms if sentence["source_id"] in term["source_ids"]]
    )
