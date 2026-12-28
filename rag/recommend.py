"""시연 및 Streamlit 추천 화면용. 결과는 합격 확률이 아닌 근거 기반 순위다."""
import json
import re
import sqlite3
from contextlib import closing

from database.connection import DEMO_DB, connect
from rag.jobs import _rows
from rag.profile import skill_key
from rag.occupations import business_role, role_match
from rag.chat.intent import role_key


def presets():
    path = DEMO_DB.with_name("vectors.json")
    if not path.is_file():
        return {}
    cache = json.loads(path.read_text(encoding="utf-8"))
    return {text: (cache["model"], vec) for text, vec in cache["questions"].items()}


def candidates(track, source, vector=None, *, sizes=False):
    def read_rows(db):
        rows = _rows(db, {"career": track}, active=source == "supabase", vector=vector)
        if sizes:
            from rag.statistics import fill_sizes
            fill_sizes(db, rows)
        return rows
    if source == "local":
        with closing(sqlite3.connect(DEMO_DB.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            return read_rows(db)
    if source != "supabase":
        raise ValueError("지원하지 않는 데이터 소스")
    with connect() as db:
        return read_rows(db)


# 직무 적합도, 보유 역량, 지역 일치 순서
WEIGHTS = {
    "직무": (70, 20, 10),
    "보유 역량": (30, 60, 10),
    "근무지": (30, 15, 55),
}


DATA_TERMS = re.compile(
    r"(?<![a-z0-9])(?:SQL|MySQL|PostgreSQL|MSSQL|NoSQL|RDBMS|DBMS|DB|ETL|ELT|Airflow|Spark)(?![a-z0-9])"
    r"|데이터베이스|데이터\s*(?:파이프라인|웨어하우스|마트|모델링|분석|시각화|전처리)", re.I)
DB_TERMS = re.compile(
    r"(?<![a-z0-9])(?:MySQL|PostgreSQL|MSSQL|NoSQL|RDBMS|DBMS|DB)(?![a-z0-9])"
    r"|데이터베이스|(?:SQL|쿼리)\s*(?:튜닝|최적화|성능)", re.I)


RELATED = {
    "클라우드엔지니어": (r"클라우드|인프라|시스템\s*엔지니어|DevOps|SRE|cloud",
                    r"클라우드|(?<![a-z])(?:AWS|Azure|GCP|cloud)(?![a-z])"),
    "해외영업": (r"영업(?!소|시간|일)|무역|수출|sales", r"해외\s*(?:영업|거래처|고객|시장|바이어)|수출\s*영업"),
}


def related_data_jobs(ranked, role):
    """이미 지원 조건을 통과한 공고에서 관련 근거가 가장 강한 세 건만 제시한다."""
    roles = set(role.split("|"))
    if role in RELATED:
        title_pattern, evidence_pattern = RELATED[role]
        ranked = [row for row in ranked if re.search(title_pattern, row["role"], re.I)]
        pattern = re.compile(evidence_pattern, re.I)
    elif roles.intersection(("dba", "데이터엔지니어", "데이터분석")):
        pattern = DB_TERMS if roles == {"dba"} else DATA_TERMS
    else:
        return []
    choices = []
    for row in ranked:
        if role != "해외영업" and business_role(row["role"]) and "데이터분석" not in roles:
            continue
        def relevance(req):
            evidence = req["evidence"]
            depth = bool(re.search(r"설계|모델링|튜닝|성능|최적화|파이프라인|전처리|시각화|ETL|Airflow|Spark", evidence, re.I))
            return depth, req["kind"] == "required", req.get("similarity", 0)
        matches = [r for r in row["requirements"] if pattern.search(r["evidence"])]
        if not matches:
            continue
        best = max(matches, key=relevance)
        choices.append(dict(row, best=best, related=True, depth=relevance(best)[0],
                            reasons=["관련 요건 · " + pattern.search(best["evidence"])[0]] + row.get("reasons", [])))
    # 같은 수준의 근거에서는 기존 프로필·지역·유사도 순위를 보존한다.
    return sorted(choices, key=lambda r: (r["local"], r["depth"]), reverse=True)[:3]


def skill_matches(reqs, tags):
    """동일 기술은 한 번만 계산하고 필수와 우대에 모두 있으면 필수로 분류한다."""
    required, preferred = {}, {}
    for req in reqs:
        bucket = preferred if req.get("kind") == "preferred" else required
        for name in req["keywords"]:
            key = skill_key(name)
            if key in tags:
                bucket.setdefault(key, name.strip())
    for key in required:
        preferred.pop(key, None)
    # 프로필에서 최대 네 기술을 기준으로 점수를 정규화한다.
    strength = min(1, (len(required) + .5 * len(preferred)) / max(1, min(4, len(tags))))
    return sorted(required.values()), sorted(preferred.values()), strength


def major_match(req, major):
    text = re.sub(r"\s", "", req["evidence"].casefold())
    value = re.sub(r"\s|학과$", "", major.casefold())
    return (len(value) >= 2 and value in text and re.search("전공|학과|계열", text)
            and not re.search("무관|제외|불가|비전공", text))


def _eligible(row, profile, region, strict, employment, text):
    """지원 조건과 검색어를 확인하고 해당 전형의 요건만 남긴다."""
    if employment != "전체" and row["employment_type"] != employment:
        return None
    track = profile.get("career")
    if track in ("신입", "경력") and row.get("career") in ("신입", "경력") and track != row["career"]:
        return None
    if track == "경력":
        years = profile.get("experience_years")
        lo, hi = row.get("experienced_min_years"), row.get("experienced_max_years")
        if years is not None and ((lo is not None and years < lo) or (hi is not None and years > hi)):
            return None
    local = region != "전국" and (row["location"] or "").startswith(region)
    if strict and region != "전국" and not local:
        return None
    reqs = [r for r in row["requirements"] if track not in ("신입", "경력")
            or r.get("applies_to", "공통") in ("공통", track)]
    if not reqs:
        return None
    matches = [r for r in reqs if text and text in r["evidence"].casefold()]
    if text and not matches and text not in (row["company"]+" "+row["role"]).casefold():
        return None
    return reqs, matches or reqs, local


def _score(row, reqs, evidence, local, tags, major, region, weights, title_fit):
    """공고별 점수와 화면에 보여 줄 근거를 함께 계산한다."""
    required, preferred, interest = skill_matches(reqs, tags)
    major_hits = [r for r in reqs if major and major_match(r, major)]
    if major_hits:
        major_hits.sort(key=lambda r: r.get("kind") != "required")
        weight = 1 if major_hits[0]["kind"] == "required" else .5
        interest = (interest * min(4, len(tags)) + weight) / (min(4, len(tags)) + 1)
    hits = sorted(required + preferred)
    job_weight, skill_weight, region_weight = weights

    def evidence_score(req):
        strength = skill_matches([req], tags)[2]
        if req in major_hits:
            strength += (1 if req["kind"] == "required" else .5) / (len(tags) + 1)
        return job_weight * req.get("similarity", 0) + skill_weight * strength

    best = max(evidence, key=evidence_score)
    similarity = max(q.get("similarity", 0) for q in evidence)
    if title_fit:
        similarity = .65 * similarity + .35 * title_fit
    score = job_weight * similarity + skill_weight * interest + region_weight * local
    reasons = []
    if title_fit:
        reasons.append("희망 직무 일치")
    if major_hits:
        reasons.append(("필수" if major_hits[0]["kind"] == "required" else "우대") + " 전공 언급 · " + major)
    if local:
        reasons.append("희망 지역 · " + region)
    # 미입력은 미보유가 아니다. 대안 조건을 쪼개지 않고 원문 전체를 보여준다.
    checks = [r for r in reqs if r.get("kind") == "required"
              and any(skill_key(k) not in tags for k in r["keywords"])
              and not (re.search(r"또는|혹은|\bor\b", r["evidence"], re.I)
                       and any(skill_key(k) in tags for k in r["keywords"]))]
    return dict(row, requirements=reqs, reasons=reasons, checks=checks,
                check=checks[0]["evidence"] if checks else "",
                matched=hits, matched_required=required, matched_preferred=preferred,
                local=local, best=best, rank_value=score)


def recommend(rows, profile, *, region="전국", employment="전체", priority="직무",
              keyword="", strict=False, top_k=7, role_score=None):
    tags = {skill_key(t) for t in profile["skills"] + profile["certificates"] if t.strip()}
    text = keyword.strip().casefold()
    major = profile.get("major") or ""
    ranking = []
    for row in rows:
        eligible = _eligible(row, profile, region, strict, employment, text)
        if eligible is None:
            continue
        reqs, evidence, local = eligible
        title_fit = role_score(row["role"]) if role_score else 0
        ranking.append(_score(row, reqs, evidence, local, tags, major, region, WEIGHTS[priority], title_fit))
    return sorted(ranking, key=lambda r: (-r["rank_value"],r["posting_job_id"]))[:top_k]


def rank_jobs(rows, profile, filters, track, targets, *, allow_related):
    """직무명이 일치하는 공고가 없을 때만 관련 요건으로 대안을 찾는다."""
    role = filters.get("role", "전체")
    roles = role.split(" / ") if role and role != "전체" and not targets else []
    prefer = filters.get("prefer")
    prefs = dict(skills=[], certificates=[], career=track, experience_years=filters.get("years"))
    prefs.update(profile)

    def title_fit(title):
        if any(role_key(r) == role_key(title) for r in roles):
            return 1
        return .8 if any(role_match(r, title, role_key) for r in roles) else 0

    hits = recommend(
        rows, prefs, region=filters.get("region", "전국"), strict=not prefer,
        employment=filters.get("employment", "전체"), top_k=len(rows),
        priority=filters.get("priority", "근무지" if prefer else "직무"),
        role_score=title_fit if roles else None,
    )
    if not roles:
        return hits
    exact = [r for r in hits if title_fit(r["role"])]
    if exact or not allow_related:
        return exact
    return related_data_jobs(hits, "|".join(map(role_key, roles)))
