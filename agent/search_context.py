"""대화별 검색 조건과 결과 ID만 보관한다. 모델에는 ID를 전달하지 않는다."""
from agent.tools import Search, LookupFilters

FILTERS = set(LookupFilters.model_fields)
FIELDS = {"filters", "query", "top_k", "skills", "certificates", "requirement_type"}


def previous_search(profile):
    state = profile.get("_search")
    if not isinstance(state, dict):
        return {}, []
    try:
        saved = Search.model_validate(state["args"]).model_dump(exclude_none=True, include=FIELDS)
        ids = state["ids"]
        if not isinstance(ids, list) or len(ids) > 20 or any(type(i) is not int for i in ids):
            return {}, []
        return saved, ids
    except (ValueError, KeyError, TypeError):
        return {}, []


def merge_search(args, previous, ids):
    """다시 지정한 필드만 교체하고 해제 요청과 지역 추가를 따로 처리한다."""
    changes = dict(args)
    mode = changes.pop("mode")
    clear = changes.pop("clear", [])
    extra = changes.pop("add_locations", [])
    if mode != "new" and not previous:
        return None
    merged = dict(previous) if mode != "new" else {}
    filters = dict(merged.pop("filters", {}))
    for key in clear:
        (filters if key in FILTERS else merged).pop(key, None)
    update = dict(changes.pop("filters", {}))
    if "career" in clear or update.get("career") == "신입":
        filters.pop("experience_years", None)
    if "experience_years" in update and filters.get("career") == "신입":
        filters["career"] = "경력"
    if extra:
        locations = [filters.get("location"), update.get("location"), *extra]
        update["location"] = ", ".join(dict.fromkeys(v for v in locations if v))
    filters.update(update)
    merged.update(changes)
    if filters:
        merged["filters"] = filters
    if mode == "within_results":
        if not ids:
            return None
        merged["within_ids"] = ids
    return merged


def search_snapshot(args, rows):
    return {"args": {k: v for k, v in args.items() if k in FIELDS},
            "ids": [row["posting_job_id"] for row in rows]}
