"""대화별 검색 조건과 결과 ID만 보관한다. 모델에는 ID를 전달하지 않는다."""
import re

from agent.tools import Search, LookupFilters
from rag.profile import CERTIFICATE, skill_key

FILTERS = set(LookupFilters.model_fields)
FIELDS = {"filters", "query", "top_k", "skills", "certificates", "requirement_type", "use_profile"}


def _certificate_filters(args, changes, message):
    # '정보처리기사 우대'는 공고의 요건이다. 사용자 보유 사실은 따로 밝혀야 한다.
    for cert in CERTIFICATE.finditer(message):
        tail = message[cert.end():]
        kind = re.match(r"\s*(?:자격증)?(?:을|를|이|가)?\s*(?:있으면\s*)?(우대|필수)", tail)
        if not kind or re.match(r"\s*(?:아닌|아니|아님|말고|제외|빼|해제)", tail[kind.end():]):
            continue
        token = cert.group()
        key = skill_key(token)
        args["requirement_type"] = "preferred" if kind[1] == "우대" else "required"
        if len(args.get("certificates", [])) < 10 and key not in {skill_key(c) for c in args.get("certificates", [])}:
            args.setdefault("certificates", []).append(token)
        if skill_key(args.get("query", "")) == key:
            args["query"] = ""
        if message.casefold().count(token.casefold()) == 1:
            for field in ("certificates", "skills"):
                if field in changes:
                    changes[field] = [v for v in changes[field] if skill_key(v) != key]
        # 보유 기술을 모두 우대해야 하는 공고로 바뀌지 않도록 한다.
        owned = {skill_key(s) for s in changes.get("skills", [])}
        if args.get("skills"):
            args["skills"] = [s for s in args["skills"] if skill_key(s) not in owned | {key}]
            if not args["skills"]:
                args.pop("skills")


def check_search_request(args, message):
    """도구가 놓치거나 프로필과 뒤바꾼 명시적 공고 조건만 원문과 대조한다."""
    count = re.search(r"(?:공고|포지션|일자리|기업|회사|상위)(?:를|을)?\s*(\d{1,2})\s*(?:건|개(?!월)|곳)", message)
    if count and 1 <= int(count[1]) <= 20:
        args["top_k"] = int(count[1])

    # '신입 공고'처럼 한 전형을 명시했는데 모델이 필터를 빠뜨린 경우만 보완한다.
    track = re.search(r"(신입|경력)(?:직)?\s*(?:채용\s*)?공고", message)
    if (track and len(set(re.findall("신입|경력", message))) == 1
            and not re.search("무관|제외|빼고|말고|해제|풀어|아닌", message)
            and "career" not in args.get("clear", [])):
        filters = args.setdefault("filters", {})
        if "experience_years" not in filters:
            filters.setdefault("career", track[1])

    changes = args.get("profile_update", {})
    if not changes.get("projects"):
        # 완료한 작업을 기술명 하나로만 축약한 경우, 자기소개 문장만 보존한다.
        for part in re.split(r"[.!]\s+|\n", message):
            if ("프로젝트" in part and len(part) <= 160
                    and re.search(r"(?:수행|구현|진행|개발|완료)했(?:어|습니다|어요)?[.]?$", part.strip())
                    and not re.search(r"팀원|타인|동료|다른 사람|공고|추천|지원자|[?@]|\d{3}[- ]?\d{3,4}[- ]?\d{4}", part)):
                changes["projects"] = [part.strip()]
                break
    _certificate_filters(args, changes, message)
    if changes.get("certificates") and not re.search(r"우대|필수|명시|요구|조건|가점", message):
        args.pop("requirement_type", None)
    changes = {k: v for k, v in changes.items() if v != []}
    if changes:
        args["profile_update"] = changes
    else:
        args.pop("profile_update", None)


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
    # 검색어를 해제해도 지역·요건만으로 조회할 때 빈 문자열이 필요하다.
    merged.setdefault("query", "")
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
