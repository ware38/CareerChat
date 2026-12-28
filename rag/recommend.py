"""시연 및 Streamlit 추천 화면용. 결과는 합격 확률이 아닌 근거 기반 순위다."""
import json
import re
import sqlite3
from contextlib import closing

from database.connection import DEMO_DB, connect
from rag.jobs import _rows, similarity_order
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
    """직무명이 없을 때 관련 요건이 명시된 후보만 별도로 검색한다."""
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
        matches = [r for r in row["requirements"] if pattern.search(r["evidence"])]
        if matches:
            choices.append(dict(row, requirements=matches, related=True))
    return similarity_order(choices)[:3]


def eligible(row, filters):
    track = filters.get("track")
    if track in ("신입", "경력") and row.get("career") in ("신입", "경력") and row["career"] != track:
        return False
    employment = filters.get("employment", "전체")
    if employment != "전체" and row["employment_type"] != employment:
        return False
    region = filters.get("region", "전국")
    if not filters.get("prefer") and region != "전국" and not (row["location"] or "").startswith(region):
        return False
    if track == "경력" and filters.get("years") is not None:
        years = filters["years"]
        lo, hi = row.get("experienced_min_years"), row.get("experienced_max_years")
        if (lo is not None and years < lo) or (hi is not None and years > hi):
            return False
    return True


def rank_jobs(rows, filters, targets, *, allow_related):
    """전형은 DB에서 걸러진다. 직무명은 후보만 제한하고 순위에는 반영하지 않는다."""
    candidates = [row for row in rows if eligible(row, filters)]
    role = filters.get("role", "전체")
    if targets or not role or role == "전체":
        return similarity_order(candidates)
    roles = role.split(" / ")
    exact = [row for row in candidates if any(role_match(r, row["role"], role_key)
             or role_key(r) == role_key(row["role"]) for r in roles)]
    if exact or not allow_related:
        return similarity_order(exact)
    return related_data_jobs(candidates, "|".join(map(role_key, roles)))
