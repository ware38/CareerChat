"""공통 검색 조건, 임베딩 검색어, 포지션별 유사도 순위."""
from rag.regions import matches
from rag.occupations import role_match, role_category
from rag.chat.intent import role_key


# 팀 API의 필드명과 채팅 Tool의 필드명을 한 곳에서 변환한다.
ALIASES = {"location": "region", "career": "track", "employment_type": "employment",
           "experience_years": "years"}


def conditions(filters=None, profile=None):
    profile = profile or {}
    result = {"track": profile.get("career"), "years": profile.get("experience_years")}
    for key, value in (filters or {}).items():
        name = ALIASES.get(key, key)
        if name not in {"track", "years", "region", "employment", "role", "prefer", "company_size", "sector"}:
            raise ValueError("지원하지 않는 필터")
        if value is not None:
            result[name] = value
    if result["track"] is None and any((filters or {}).get(k) is not None for k in ("years", "experience_years")):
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
    if employment != "전체" and row["employment_type"] != employment:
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


def similarity_order(rows):
    """포지션별 최고 유사도와 그 원문을 선택한다. 동점과 일반 조회는 ID 순이다."""
    results = []
    for row in rows:
        if not row["requirements"]:
            continue
        best = max(row["requirements"], key=lambda req: req.get("similarity", -float("inf")))
        results.append(dict(row, best=best, similarity=best.get("similarity")))
    return sorted(results, key=lambda r: (r["similarity"] is None, -(r["similarity"] or 0), r["posting_job_id"]))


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


def database_role(text):
    return role_category(text) == "database_admin"


def title_matches(role, title):
    if database_role(role) and database_role(title):
        return True
    return any(role_match(part, title, role_key) for part in role.split(" / "))
