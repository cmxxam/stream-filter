def context_window(sentences: list[dict], *, following: bool = False) -> list[dict]:
    window, size = [], 0
    for sentence in sentences if following else reversed(sentences):
        if sentence.get("deleted"):
            continue
        text = sentence.get("revised") if sentence.get("revised") is not None else sentence["text"]
        if size + len(text) > 1600:
            break
        window.append(sentence)
        size += len(text)
    return window if following else list(reversed(window))


def source_version(row: dict) -> dict:
    return {
        "source_id": row["source_id"],
        "text": row["text"],
        "revised": row.get("revised"),
        "revision": row.get("revision", 0),
        "deleted": bool(row.get("deleted")),
    }


def candidate_context_sources(targets: list[dict], sentences: list[dict]) -> list[dict]:
    ids = {row["source_id"] for row in targets}
    before = context_window([row for row in sentences if row["source_id"] < min(ids)])
    after = context_window(
        [row for row in sentences if row["source_id"] > max(ids)], following=True
    )
    return [source_version(row) for row in [*before, *targets, *after]]


def candidate_context_valid(report: dict, sentences: list[dict]) -> bool:
    current = {row["source_id"]: source_version(row) for row in sentences}
    return all(current.get(row["source_id"]) == row for row in report.get("context_sources", []))
