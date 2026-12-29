"""A 담당 검색·상세·통계. 키워드 또는 선택적 코사인 유사도 검색."""
import json
import math
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from contextlib import closing
from database.connection import DEMO_DB, connect, run
from rag import statistics, vectors
from rag.profile import skill_key
from rag.recommend import database_role, conditions, eligible, embedding_query, similarity_order, title_matches

FIELDS = {"role", "location", "career", "employment_type", "company_size", "sector"}


def _rows(db, filters=None, *, active=False, job_id=None, job_ids=None, vector=None):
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
    if job_ids is not None:
        if not job_ids:
            return []
        where.append("j.posting_job_id IN (" + ",".join(["%s"] * len(job_ids)) + ")")
        params.extend(job_ids)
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
             r.requirement_id,r.name,r.kind,r.applies_to,r.evidence,s.name AS keyword,s.category AS tag_category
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
        category = r.pop("tag_category")
        req = {k: r.pop(k) for k in ("kind", "name", "applies_to", "evidence")}
        job = rows.setdefault(jid, dict(**r, requirements=[]))
        if rid is None or (filters.get("career") and req["applies_to"] not in ("공통", filters["career"])):
            continue
        if rid not in reqs:
            reqs[rid] = dict(**req, keywords=[])
            if similarity is not None:
                reqs[rid]["similarity"] = similarity
            job["requirements"].append(reqs[rid])
        if category == "competency":
            reqs[rid].setdefault("competency_codes", []).append(tag)
        elif tag:
            reqs[rid]["keywords"].append(tag)
    return list(rows.values())


def get_job_detail(posting_job_id: int) -> dict | None:
    if type(posting_job_id) is not int:
        raise ValueError("포지션 ID는 정수입니다.")
    with connect() as db:
        rows = _rows(db, job_id=posting_job_id)
    return rows[0] if rows else None


def certificate_scores(certificates):
    """활성 매핑만 사용한다. SQLD와 SQLP 등 같은 역량은 최고점 하나만 인정한다."""
    def key(value):
        return "".join(value.casefold().split())

    held = {key(c) for c in certificates if c.strip()}
    scores = {}
    if not held:
        return scores
    with connect() as db:
        if isinstance(db, sqlite3.Connection) and not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='certification_scores'").fetchone():
            return scores
        for row in db.execute("""SELECT cert_name,skill_id,score FROM certification_scores
                                 WHERE status='active' ORDER BY cert_id"""):
            name = row["cert_name"]
            short, _, desc = name.partition(" (")
            aliases = {key(name), key(short)}
            if desc:
                aliases.add(key(desc.rstrip(")")))
            code = row["skill_id"]
            if held & aliases and row["score"] > scores.get(code, (0, ""))[0]:
                scores[code] = (row["score"], name)
    return scores


def get_job_details(ids):
    """후보 전체의 필수·우대 원문을 한 번에 조회한다. 검색어와 일치한 문장만 평가하지 않는다."""
    with connect() as db:
        return {r["posting_job_id"]: r for r in _rows(db, active=True, job_ids=ids)}


def candidates(filters, *, source="supabase", vector=None, sizes=False):
    """운영 DB는 접수 중인 공고만, 로컬 시연은 수집 당시 자료를 사용한다."""
    if source not in ("supabase", "local"):
        raise ValueError("지원하지 않는 데이터 소스")
    local = source == "local"
    connection = closing(sqlite3.connect(DEMO_DB.as_uri() + "?mode=ro", uri=True)) if local else connect()
    with connection as db:
        if local:
            db.row_factory = sqlite3.Row
        sql_filters = {"career": filters.get("track"), "sector": filters.get("sector")}
        rows = _rows(db, sql_filters, active=not local, vector=vector)
        rows = [r for r in rows if r["requirements"] and eligible(r, filters)]
        if sizes or filters.get("company_size"):
            statistics.fill_sizes(db, rows)
        if filters.get("company_size"):
            rows = [r for r in rows if r["company_size"] == filters["company_size"]]
        return rows


def _mentions(req, term):
    key = skill_key(term)
    if any(skill_key(tag) == key for tag in req.get("keywords", [])):
        return True
    # 원문에서 줄바꿈이 들어간 자격증도 찾되 SQL과 MySQL, SQLD는 구분한다.
    pattern = re.escape(key).replace(r"\ ", r"\s+")
    if re.fullmatch("[가-힣]+", key):
        pattern = r"\s*".join(key)
    else:
        pattern = r"(?<![a-z0-9])" + pattern + r"(?![a-z0-9])"
    return bool(re.search(pattern, req["evidence"], re.I))


def _matching(rows, kind, terms):
    if kind not in (None, "required", "preferred"):
        raise ValueError("지원하지 않는 요건 구분")
    for row in rows:
        reqs = [r for r in row["requirements"] if not kind or r["kind"] == kind]
        if terms:
            # 같은 포지션에서 모든 지정 항목을 확인한 뒤 해당 근거만 반환한다.
            matches = [[r for r in reqs if _mentions(r, word)] for word in terms]
            if not all(matches):
                continue
            reqs = [r for r in reqs if any(r in group for group in matches)]
        if reqs:
            yield dict(row, requirements=reqs)


def get_skill_stats(skill: str, filters: dict | None = None, *, requirement_type=None) -> dict:
    filters = dict(filters or {})
    kind = filters.pop("kind", requirement_type)
    if kind not in (None, "required", "preferred"):
        raise ValueError("kind는 required 또는 preferred입니다.")
    scope = conditions(filters)
    rows = statistics.for_role(candidates(scope), scope.get("role"))
    matched = sum(1 for _ in _matching(rows, kind, [skill]))
    return dict(skill=skill, matched=matched, total=len(rows), rate=matched/len(rows) if rows else None)


def search_rows(query, filters=None, top_k=5, *, profile=None, semantic=True,
                source="supabase", vectorize=None, targets=(), requirement_type=None, terms=(), within_ids=None,
                include_reserve=False):
    """채팅과 팀 API가 공유하는 검색. 번호 선택 시 검색 순위 대신 선택 순서를 보존한다."""
    if type(top_k) is not int or not 1 <= top_k <= 20:
        raise ValueError("top_k는 1~20")
    scope = conditions(filters, profile)
    role = scope.get("role")
    profile = profile or {}
    vector = None
    if semantic and not targets:
        skills = [] if terms or requirement_type else (profile.get("skills") or []) + (profile.get("certificates") or [])
        text = embedding_query(role, query, skills)
        if text:
            vector = (vectorize or vectors.query_vector)(text)
    rows = candidates(scope, source=source, vector=vector)
    if within_ids is not None:
        allowed = set(within_ids)
        rows = [row for row in rows if row["posting_job_id"] in allowed]
    if targets:
        by_id = {r["posting_job_id"]: r for r in similarity_order(rows)}
        return [by_id[i] for i in targets] if all(i in by_id for i in targets) else []
    if vector is None and role and role != "전체":
        if semantic:
            rows = [r for r in rows if title_matches(role, r["role"])]
        else:
            rows = [r for r in rows if r["role"] == role]
    if not semantic and query.strip():
        keyword = query.strip().casefold()
        rows = [r for r in rows if keyword in " ".join(
            [str(r[k]) for k in FIELDS | {"company"} if r.get(k)]
            + [q["evidence"] for q in r["requirements"]]).casefold()]
    if terms or requirement_type:
        rows = _matching(rows, requirement_type, terms)
    ordered = similarity_order(rows)
    if semantic and database_role(role or query):
        # 자격증 우대 문장 때문에 DBA가 후보 밖으로 밀리지 않게 한다.
        ordered.sort(key=lambda row: not database_role(row["role"]))
    # 맞춤 검색만 동일한 임베딩·정형 필터로 두 묶음을 추가 확보한다.
    # 처음 한 묶음에서 평가 가능한 공고가 충분하면 예비 후보를 채점하지 않는다.
    return ordered[:top_k * 3 if include_reserve else top_k]


def search_jobs(query: str, filters: dict | None = None, top_k: int = 5,
                *, profile: dict | None = None, semantic: bool = True,
                certificates=None, skills=None, requirement_type=None, within_ids=None,
                include_reserve=False) -> list[dict]:
    """팀 연동용 Source 목록. 상세 요건은 선택한 ID로 다시 조회한다."""
    terms = [*(certificates or []), *(skills or [])]
    rows = search_rows(query, filters, top_k, profile=profile, semantic=semantic,
                       terms=terms, requirement_type=requirement_type, within_ids=within_ids,
                       include_reserve=include_reserve)
    for row in rows:
        requirements = row.pop("requirements")
        best = row.pop("best")
        if row["similarity"] is None or terms or requirement_type:
            if row["similarity"] is None:
                row.pop("similarity")
            # 원문 내부의 줄바꿈과 실제 요건 사이의 구분을 분리한다.
            labels = {"required": "필수", "preferred": "우대"}
            row["excerpt"] = "\n".join(
                f"[{labels[q['kind']]}] {' '.join(q['evidence'].split())}" for q in requirements
            )
        else:
            row["excerpt"] = " ".join(best["evidence"].split())
    return rows
