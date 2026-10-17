from stream_filter.llm.audio_context import candidate_context_valid

QUALITY_POLICY_VERSION = 1


def quality_context(scene: dict) -> dict:
    return {
        key: scene.get(key)
        for key in ("version", "focus", "profile", "topics", "rules", "recognition_context")
    }


def source_quality(
    sentence: dict, *, sentences: list[dict] | None = None, context: dict | None = None
) -> dict:
    if sentence.get("revised") is not None:
        return {"verdict": "manual", "reason": "人工修订，原始识别文字另存", "issues": []}
    source_id = sentence["source_id"]
    revision = sentence.get("revision", 0)
    for batch in reversed(sentence.get("semantic_reviews", [])):
        if batch.get("quality_policy_version") != QUALITY_POLICY_VERSION:
            continue
        versions = batch.get("source_revisions", {})
        if versions.get(source_id, versions.get(str(source_id))) != revision:
            continue
        if sentences is not None and (
            not batch.get("context_sources") or not candidate_context_valid(batch, sentences)
        ):
            continue
        if context is not None and batch.get("context_snapshot") != quality_context(context):
            continue
        check = next(
            (
                entry
                for entry in batch.get("sentence_checks", [])
                if entry["source_id"] == source_id
            ),
            None,
        )
        if check is None:
            continue
        issues = [note for note in batch.get("annotations", []) if note["source_id"] == source_id]
        confirmed = {
            note["original"]
            for note in sentence.get("annotations", [])
            if note.get("status") == "confirmed"
        }
        issues = [note for note in issues if note["original"] not in confirmed]
        return {
            "verdict": check["verdict"] if issues or check["verdict"] == "incomplete" else "clear",
            "reason": check["reason"],
            "issues": issues,
            "batch_id": batch["batch_id"],
        }
    return {"verdict": "unchecked", "reason": "当前版本尚未完成逐句文本核验", "issues": []}


def uncertain_evidence(source_seqs: list[int] | tuple[int, ...], sources: dict) -> list[dict]:
    warnings = []
    for index in source_seqs:
        quality = sources[index].quality
        if quality and quality["verdict"] in {"unchecked", "suspect", "incomplete"}:
            warnings.append({"seq": index, **quality})
    return warnings


def combined_source_quality(
    targets: list[dict], *, sentences: list[dict] | None = None, context: dict | None = None
) -> dict:
    reports = [source_quality(row, sentences=sentences, context=context) for row in targets]
    order = {"manual": 0, "clear": 1, "suspect": 2, "incomplete": 3, "unchecked": 4}
    verdict = max((report["verdict"] for report in reports), key=order.get, default="unchecked")
    return {
        "verdict": verdict,
        "reason": "；".join(dict.fromkeys(report["reason"] for report in reports)),
        "issues": [issue for report in reports for issue in report["issues"]],
    }
