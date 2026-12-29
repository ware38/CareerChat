"""대화별 검색 조건과 결과 ID만 보관한다. 모델에는 ID를 전달하지 않는다."""
import re

from agent.tools import LookupFilters, Search, Summary
from rag.occupations import ROLE_LABELS, SPECIALTIES
from rag.profile import CERTIFICATE, skill_key
from rag.regions import AREA, region_text

FILTERS = set(LookupFilters.model_fields)
FIELDS = {"filters", "query", "top_k", "skills", "certificates", "requirement_type", "use_profile"}
ROLE_NAMES = [v for k, v in ROLE_LABELS.items() if k != "unclassified"] + list(SPECIALTIES)
ROLE_NAMES += ["DB 엔지니어", "서버 개발자", "데이터 분석가", "백엔드 개발자", "프론트엔드 개발자"]
ROLE_WORD = re.compile(r"(?<![가-힣a-z0-9])(" + "|".join(
    re.escape(name).replace(r"\ ", r"\s*") for name in sorted(ROLE_NAMES, key=len, reverse=True)
) + r")(?![a-z0-9])", re.I)


def interest_scope(message):
    """희망 직무 질문에 '서울에서 데이터 분석을 하고 싶어'처럼 답한 경우만 보완한다."""
    text = region_text(message)
    areas = list(AREA.finditer(text))
    if len(areas) != 1 or re.search("무관|제외|말고|아닌|아니라|빼고|싫|않", text):
        return {}
    area = areas[0]
    role = ROLE_WORD.search(text, area.end())
    if (not role or not re.fullmatch(r"에서(?:만)?\s*", text[area.end():role.start()])
            or not re.match(r"[을를]\s*하고\s*싶(?:어|다|습니다)", text[role.end():])):
        return {}
    return {"location": area[1], "role": role[1]}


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


def _check_scope(args, message):
    if re.search("제외|빼고|말고|해제|풀어|아닌|대신", message):
        return
    # 빠진 필드만 보완한다. 복수 직무, 직무 전환, 경험 소개는 모델이 해석한다.
    text = region_text(message)
    roles = list(ROLE_WORD.finditer(text))
    clear = args.get("clear", [])
    if (len(roles) == 1 and "role" not in clear and args.get("skill") != roles[0][1]
            and re.match(r"\s*(?:(?:신입|경력)직?\s*)?(?:채용\s*)?공고", text[roles[0].end():])):
        role = roles[0][1]
        if role != args.get("query"):
            args.setdefault("filters", {}).setdefault("role", role)
        text = text.replace(role, "", 1)
    areas = list(AREA.finditer(text))
    if (len(areas) == 1 and areas[0].start() == 0 and not args.get("add_locations") and "location" not in clear
            and re.match(r"(?:에서)?\s*(?:신입|경력|채용)?\s*공고", text[areas[0].end():])):
        args.setdefault("filters", {}).setdefault("location", areas[0][1])
    # '신입 공고'처럼 한 전형을 명시했는데 모델이 필터를 빠뜨린 경우만 보완한다.
    track = re.search(r"(신입|경력)(?:직)?\s*(?:채용\s*)?공고", message)
    if (track and len(set(re.findall("신입|경력", message))) == 1
            and "무관" not in message and "career" not in clear):
        filters = args.setdefault("filters", {})
        if "experience_years" not in filters:
            filters.setdefault("career", track[1])


def check_statistics_request(args, message, previous=None):
    """형식만 바꾸면 직전 통계를 재사용하고, 새 통계는 명시된 모집 범위만 보완한다."""
    compact = "".join(message.split())
    table_only = re.fullmatch(r"(?:그럼|그걸|이걸)?표로도?(?:다시)?(?:보여|정리해|만들어)?(?:줘|주세요)?[요.!?~]*", compact)
    if table_only and isinstance(previous, dict) and previous:
        # 브라우저에서 복원한 값도 이번 도구의 규격으로 검증한다.
        scope = {"group_by": "all", **previous}
        try:
            restored = Summary.model_validate(scope).model_dump(exclude_none=True)
        except ValueError:
            return
        args.clear()
        args.update(restored)
        return

    _check_scope(args, message)
    if re.search("무관|제외|빼고|말고|해제|풀어|아닌|대기업|중견기업|중소기업|사기업|민간", compact):
        return
    if (re.search(r"(?:공공기관|공기업)의?전산직", compact)
            and not re.search(r"전산직(?:과|및|또는|이나|[·/,])", compact)
            and args.get("skill") != "전산직"):
        filters = args.setdefault("filters", {})
        filters.setdefault("company_size", "국내 공공기관·공기업")
        filters.setdefault("role", "전산직")


def check_search_request(args, message):
    """도구가 놓치거나 프로필과 뒤바꾼 명시적 공고 조건만 원문과 대조한다."""
    count = re.search(r"(?:공고|포지션|일자리|기업|회사|상위)(?:를|을)?\s*(\d{1,2})\s*(?:건|개(?!월)|곳)", message)
    if count and 1 <= int(count[1]) <= 20:
        args["top_k"] = int(count[1])

    _check_scope(args, message)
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
