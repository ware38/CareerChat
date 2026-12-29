"""공통 검색 조건, 임베딩 검색어, 포지션별 유사도 순위."""
from rag.regions import matches
from rag.occupations import DB_ROLE, SPECIALTIES, role_match, role_category, role_code
from rag.profile import CERTIFICATE, TECH
from rag.chat.intent import role_key


# 팀 API의 필드명과 채팅 Tool의 필드명을 한 곳에서 변환한다.
ALIASES = {"location": "region", "career": "track", "employment_type": "employment",
           "experience_years": "years"}
SPECIALTY_NAMES = {role_key(name): name for name in SPECIALTIES}
INTERN_TYPES = {
    "인턴": ("인턴", "채용연계형 인턴"),
    "일반인턴": ("인턴",),
    "채용연계인턴": ("채용연계형 인턴",),
    "채용연계형인턴": ("채용연계형 인턴",),
}


def conditions(filters=None, profile=None):
    profile = profile or {}
    result = {"track": profile.get("career"), "years": profile.get("experience_years")}
    for key, value in (filters or {}).items():
        name = ALIASES.get(key, key)
        if name not in {"track", "years", "region", "employment", "role", "prefer", "company_size", "sector"}:
            raise ValueError("지원하지 않는 필터")
        if value is not None:
            result[name] = value
    # 기존 대화에는 경력 연수만 저장된 경우가 있다. 미선택 상태의 기본값 0은 전형으로 보지 않는다.
    explicit_years = any((filters or {}).get(k) is not None for k in ("years", "experience_years"))
    if result["track"] is None and (explicit_years or result["years"] not in (None, 0)):
        result["track"] = "경력"
    if result["track"] == "전체":
        result["track"] = None
    if result["track"] not in (None, "신입", "경력"):
        raise ValueError("지원 전형은 신입 또는 경력입니다.")
    if result["track"] != "경력":
        result["years"] = None
    elif result["years"] is not None:
        years = result["years"]
        if type(years) not in (int, float) or not 0 <= years <= 100:
            raise ValueError("경력 연수는 0~100 사이의 숫자여야 합니다.")
    return result


def eligible(row, filters):
    track = filters.get("track")
    if track in ("신입", "경력") and row.get("career") in ("신입", "경력") and row["career"] != track:
        return False
    employment = filters.get("employment", "전체")
    # 포괄적인 인턴 요청만 두 유형을 허용한다. 직무명이나 본문의 인턴 경험은 보지 않는다.
    if employment != "전체":
        key = "".join(employment.split()).replace("인턴십", "인턴")
        if row["employment_type"] not in INTERN_TYPES.get(key, (employment,)):
            return False
    region = filters.get("region", "전국")
    if not filters.get("prefer") and not matches(row["location"], region):
        return False
    if track == "경력" and filters.get("years") is not None:
        years = filters["years"]
        lo, hi = row.get("experienced_min_years"), row.get("experienced_max_years")
        if (lo is not None and years < lo) or (hi is not None and years > hi):
            return False
    return True


def similarity_order(rows, *, role=""):
    """최고 유사도 요건을 고르고 희망 직무군, 유사도 내림차순, ID 순으로 정렬한다."""
    def order(row):
        related = bool(role) and not title_matches(role, row["role"])
        score = row["similarity"]
        return related, score is None, -(score or 0), row["posting_job_id"]

    results = []
    for row in rows:
        if not row["requirements"]:
            continue
        best = max(row["requirements"], key=lambda req: req.get("similarity", -float("inf")))
        results.append(dict(row, best=best, similarity=best.get("similarity")))
    return sorted(results, key=order)


def embedding_query(role, topic, skills=()):
    """같은 문구는 한 번만 넣고 SQL·SQLD와 Spring Boot·Spring Security는 구분한다."""
    def contains(text, phrase):
        return f" {phrase.casefold()} " in f" {text.casefold()} "

    role = " ".join((role or "").split())
    text = " ".join((topic or "").split())
    if role and role != "전체" and not contains(text, role):
        text = role if contains(role, text) else f"{role} {text}".strip()
    for value in skills:
        phrase = " ".join(value.split())
        if phrase and not contains(text, phrase):
            text = f"{text} {phrase}".strip()
    return text


def requested_role(role, query=""):
    """직무가 빠졌을 때도 검색어 전체가 직무명인 경우에만 직무군을 추론한다."""
    name = (role or query or "").strip()
    if not name or name in ("기타", "전체") or TECH.fullmatch(name) or CERTIFICATE.fullmatch(name):
        return ""
    if role or role_code(name) or role_key(name) in SPECIALTY_NAMES:
        return name
    # 기존 'DB 엔지니어 SQLD'와 같은 검색도 직무명만 분리한다.
    db = DB_ROLE.search(name)
    return db[0] if db and role_category(name) == "database_admin" else ""


def title_matches(role, title):
    for part in role.split(" / "):
        key = role_key(part)
        if not key:
            continue
        code = role_code(part)
        if code:
            if role_category(title) == code:
                return True
        elif role_match(SPECIALTY_NAMES.get(key, part), title or "", role_key):
            return True
    return False
