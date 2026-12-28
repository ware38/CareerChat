"""A 담당 검색·상세·통계. 키워드 또는 선택적 코사인 유사도 검색."""
import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from database.connection import connect, run

FIELDS = {"role", "location", "career", "employment_type", "company_size", "sector"}


def _rows(db, filters=None, *, active=False, job_id=None, vector=None):
    filters = filters or {}
    if filters.keys() - FIELDS:
        raise ValueError("지원하지 않는 필터")
    where, params = ["1=1"], []
    if active:
        today = datetime.now(timezone(timedelta(hours=9))).date()
        where.extend(["p.is_closed IS FALSE", "(p.application_start IS NULL OR p.application_start<=%s)",
                      "(p.deadline IS NULL OR p.deadline>=%s)"])
        params.extend([today, today])
    if job_id is not None:
        where.append("j.posting_job_id=%s")
        params.append(job_id)
    for key, val in filters.items():
        if val is None:
            continue
        if key == "career":
            if val not in ("신입", "경력"):
                raise ValueError("지원 전형은 신입 또는 경력입니다.")
            where.append("j.accepts_entry IS TRUE" if val == "신입" else "j.accepts_experienced IS TRUE")
        else:
            where.append(f"{key}=%s")
            params.append(val)
    similarity, join = "", ""
    if vector is not None:
        model, query = vector
        join = " JOIN chunks ch ON ch.chunk_id=jc.chunk_id "
        where.extend(["ch.embedding IS NOT NULL", "ch.embedding_model=%s"])
        params.append(model)
        if isinstance(db, sqlite3.Connection):
            def cosine(val):
                other = json.loads(val)
                return sum(a*b for a,b in zip(query, other, strict=True)) / (math.hypot(*query)*math.hypot(*other))
            db.create_function("cosine", 1, cosine)
            similarity = "cosine(ch.embedding) AS similarity,"
        else:
            db.execute("SET LOCAL search_path = public, extensions")
            similarity = "1 - (ch.embedding <=> %s::vector) AS similarity,"
            params.insert(0, json.dumps(query, allow_nan=False))
    sql = f"""SELECT {similarity} p.posting_id,j.posting_job_id,c.name AS company,c.company_size,c.sector,
             COALESCE(j.source_url,p.source_url) AS source_url,j.role,j.location,j.employment_type,
             j.experienced_min_years,j.experienced_max_years,
             CASE WHEN j.accepts_entry AND j.accepts_experienced THEN '신입·경력'
                  WHEN j.accepts_entry THEN '신입' WHEN j.accepts_experienced THEN '경력' END AS career,
             r.requirement_id,r.name,r.kind,r.applies_to,r.evidence,s.name AS keyword
             FROM posting_jobs j JOIN postings p ON p.posting_id=j.posting_id
             JOIN companies c ON c.company_id=p.company_id
             LEFT JOIN job_chunks jc ON jc.posting_job_id=j.posting_job_id
             {join}
             LEFT JOIN requirements r ON r.job_chunk_id=jc.job_chunk_id
             LEFT JOIN requirement_skills rs ON rs.requirement_id=r.requirement_id
             LEFT JOIN skills s ON s.skill_id=rs.skill_id WHERE """
    rows, reqs = {}, {}
    for rec in run(db, sql + " AND ".join(where) + " ORDER BY j.posting_job_id,r.requirement_id,s.name", params):
        r = dict(rec)
        similarity = r.pop("similarity", None)
        jid, rid, tag = r["posting_job_id"], r.pop("requirement_id"), r.pop("keyword")
        req = {k: r.pop(k) for k in ("kind", "name", "applies_to", "evidence")}
        job = rows.setdefault(jid, dict(**r, requirements=[]))
        if rid is None or (filters.get("career") and req["applies_to"] not in ("공통", filters["career"])):
            continue
        if rid not in reqs:
            reqs[rid] = dict(**req, keywords=[])
            if similarity is not None:
                reqs[rid]["similarity"] = similarity
            job["requirements"].append(reqs[rid])
        if tag:
            reqs[rid]["keywords"].append(tag)
    return list(rows.values())


def get_job_detail(posting_job_id: int) -> dict | None:
    if type(posting_job_id) is not int:
        raise ValueError("포지션 ID는 정수입니다.")
    with connect() as db:
        rows = _rows(db, job_id=posting_job_id)
    return rows[0] if rows else None


def get_skill_stats(skill: str, filters: dict | None = None) -> dict:
    with connect() as db:
        rows = _rows(db, filters)
    matched = sum(any(skill.casefold() == k.casefold() for req in r["requirements"]
                      for k in req["keywords"]) for r in rows)
    return dict(skill=skill, matched=matched, total=len(rows), rate=matched/len(rows) if rows else None)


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
    """희망 직무와 업무, 기술을 하나의 검색 문장으로 만든다."""
    role = (role or "").strip()
    topic = (topic or "").strip()
    terms = [role] if role and role != "전체" else []
    for term in (topic, *skills):
        term = term.strip()
        if term and term.casefold() not in {t.casefold() for t in terms}:
            terms.append(term)
    return " ".join(terms)


def search_jobs(query: str, filters: dict | None = None, top_k: int = 5,
                *, profile: dict | None = None, semantic: bool = True) -> list[dict]:
    """profile은 팀 호출 규격을 위해 받는다. 검색 조건은 filters로 전달한다."""
    if type(top_k) is not int or not 1 <= top_k <= 20:
        raise ValueError("top_k는 1~20")
    query = query.strip()
    vector = None
    if semantic:
        filters = dict(filters or {})
        query = embedding_query(filters.pop("role", None), query)
    if semantic and query:
        from rag.vectors import query_vector
        vector = query_vector(query)
    with connect() as db:
        rows = _rows(db, filters, active=True, vector=vector)
    results = []
    for row in similarity_order(rows):
        requirements = row.pop("requirements")
        best = row.pop("best")
        row["excerpt"] = best["evidence"]
        if vector is None:
            row.pop("similarity")
            row["excerpt"] = " / ".join(q["evidence"] for q in requirements)
            text = " ".join(str(v) for k, v in row.items() if k in FIELDS | {"company", "excerpt"} and v)
            if query.casefold() not in text.casefold():
                continue
        results.append(row)
    return results[:top_k]
