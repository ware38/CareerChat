"""공고 메타데이터와 B의 추출 결과를 결합한 JSON 한 건을 트랜잭션으로 적재한다."""
from contextlib import nullcontext
import json
from database.connection import connect, run
from rag.competencies import CATEGORY, codes

TRACKS = {"신입": (True, False), "경력": (False, True), "신입·경력": (True, True),
          "무관": (True, True), None: (None, None)}
TYPES = {"정규직", "계약직", "인턴", "채용연계형 인턴", "기타", None}


def required(obj, key):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} 문자열이 필요합니다.")
    return value.strip()


def insert(db, table, fields, pk, unique=()):
    # 테이블명과 열 이름은 코드 내부에서만 지정한다.
    cols = ",".join(fields)
    marks = ",".join(["%s"] * len(fields))
    sql = f"INSERT INTO {table} ({cols}) VALUES ({marks})"
    if unique:
        updates = ",".join(f"{k}=excluded.{k}" for k in fields if k not in unique)
        sql += f" ON CONFLICT ({','.join(unique)}) DO UPDATE SET {updates or 'name=excluded.name'}"
    return run(db, sql + f" RETURNING {pk}", fields.values()).fetchone()[pk]


def save_posting(data, *, vectors=None, model=None, connection=None):
    if vectors is not None and not model:
        raise ValueError("임베딩 모델명이 필요합니다.")
    raw = required(data, "raw_text")
    site, external = required(data, "source_site"), required(data, "source_posting_id")
    url, name = required(data, "source_url"), required(data, "company")
    title = data.get("title") or required(data, "title_summary")
    jobs = data.get("jobs")
    if not jobs or len({required(j, "source_position_id") for j in jobs}) != len(jobs):
        raise ValueError("포지션이 없거나 외부 포지션 ID가 중복됩니다.")
    if data.get("is_closed") is not None and type(data["is_closed"]) is not bool:
        raise ValueError("is_closed는 true, false, null 중 하나입니다.")
    with (connect() if connection is None else nullcontext(connection)) as db:
        existing = run(db, """SELECT p.company_id,c.name FROM postings p JOIN companies c
            ON c.company_id=p.company_id WHERE source_site=%s AND source_posting_id=%s""",
            (site, external)).fetchone()
        if existing and existing["name"] != name:
            raise ValueError("기존 공고와 회사명이 다릅니다.")
        company = existing["company_id"] if existing else insert(db, "companies",
            dict(name=name, sector=data.get("sector"), company_size=data.get("company_size"),
                 industry=data.get("industry")), "company_id")
        if existing and data.get("company_size"):
            run(db, "UPDATE companies SET company_size=%s WHERE company_id=%s AND company_size IS NULL",
                (data["company_size"], company))
        pid = insert(db, "postings", dict(company_id=company, source_site=site,
            source_posting_id=external, title=title, source_url=url,
            application_start=data.get("application_start"), deadline=data.get("deadline"),
            is_closed=data.get("is_closed")), "posting_id", ("source_site", "source_posting_id"))
        if existing:
            run(db, "UPDATE postings SET collected_at=CURRENT_TIMESTAMP WHERE posting_id=%s", (pid,))
        selected = data.get("selected_source_position_id")
        partial = len(jobs) == 1 and selected == jobs[0]["source_position_id"]
        key = "posting:" + selected if partial else "posting"
        old = run(db, """SELECT document_id,doc_key FROM documents WHERE posting_id=%s
                  AND doc_type='posting'""", (pid,)).fetchall()
        for row in old:
            if row["doc_key"] != key:
                if partial and row["doc_key"].startswith("posting:"):
                    continue
                raise ValueError("전체 공고와 부분 발췌를 혼합할 수 없습니다.")
            if not partial:
                saved = run(db, "SELECT source_position_id FROM posting_jobs WHERE posting_id=%s", (pid,))
                if {r["source_position_id"] for r in saved} - {j["source_position_id"] for j in jobs}:
                    raise ValueError("기존 포지션이 누락되어 공고 갱신을 중단합니다.")
            # 동일 문서의 파생 데이터만 교체한다. 중간 실패 시 전체 트랜잭션을 되돌린다.
            links = "SELECT job_chunk_id FROM job_chunks JOIN chunks USING(chunk_id) WHERE document_id=%s"
            reqs = f"SELECT requirement_id FROM requirements WHERE job_chunk_id IN ({links})"
            args = (row["document_id"],)
            run(db, f"DELETE FROM requirement_skills WHERE requirement_id IN ({reqs})", args)
            run(db, f"DELETE FROM requirements WHERE job_chunk_id IN ({links})", args)
            run(db, f"DELETE FROM job_chunks WHERE job_chunk_id IN ({links})", args)
            run(db, "DELETE FROM chunks WHERE document_id=%s", args)
        doc_url = (jobs[0].get("source_url") or url) if partial else url
        doc = insert(db, "documents", dict(posting_id=pid, doc_key=key, source_url=doc_url,
                     doc_type="posting", raw_text=raw), "document_id", ("posting_id", "doc_key"))
        chunks, ids = {}, []
        for j in jobs:
            role = required(j, "role")
            if j.get("career") not in TRACKS or j.get("employment_type") not in TYPES:
                raise ValueError("전형 또는 고용형태를 확인하세요.")
            entry, exp = TRACKS[j.get("career")]
            jid = insert(db, "posting_jobs", dict(posting_id=pid, source_position_id=j["source_position_id"],
                position_title=j.get("position_title") or role, role=role, location=j.get("location"),
                employment_type=j.get("employment_type"), source_url=j.get("source_url"),
                accepts_entry=entry, accepts_experienced=exp, experienced_min_years=j.get("experienced_min_years"),
                experienced_max_years=j.get("experienced_max_years")), "posting_job_id",
                ("posting_id", "source_position_id"))
            ids.append(jid)
            for req in j["requirements"]:
                evidence = required(req, "evidence")
                if evidence not in raw:
                    raise ValueError(f"원문에 없는 근거: {evidence}")
                if evidence not in chunks:
                    encoded = json.dumps(vectors[evidence], allow_nan=False) if vectors is not None else None
                    chunks[evidence] = insert(db, "chunks", dict(posting_id=pid, document_id=doc,
                        chunk_no=len(chunks), content=evidence, embedding=encoded,
                        embedding_model=model if encoded else None), "chunk_id", ("document_id", "chunk_no"))
                link = insert(db, "job_chunks", dict(posting_id=pid, posting_job_id=jid,
                    chunk_id=chunks[evidence]), "job_chunk_id", ("posting_job_id", "chunk_id"))
                rid = insert(db, "requirements", dict(job_chunk_id=link, kind=req["kind"],
                    applies_to=req["applies_to"], name=required(req, "name"), evidence=evidence),
                    "requirement_id", ("job_chunk_id", "kind", "applies_to", "name"))
                for code in codes(evidence):
                    sid = insert(db, "skills", dict(category=CATEGORY, name=code), "skill_id", ("category", "name"))
                    run(db, "INSERT INTO requirement_skills VALUES (%s,%s) ON CONFLICT DO NOTHING", (rid, sid))
                certs = set(j.get("named_preferred_certificates", []))
                for tag in set(req.get("keywords", [])) | certs:
                    if not tag.strip() or tag.casefold() not in evidence.casefold():
                        continue
                    category = "certificate" if tag in certs else "skill"
                    sid = insert(db, "skills", dict(category=category, name=tag), "skill_id", ("category", "name"))
                    run(db, "INSERT INTO requirement_skills VALUES (%s,%s) ON CONFLICT DO NOTHING", (rid, sid))
        return ids


def save_references(rows, model):
    """한 트랜잭션에서 B등급 최신 목록을 교체하고 건수를 확인한다."""
    from psycopg.types.json import Jsonb
    from rag.skill_evidence import cached

    if not rows or any(r["grade"] != "B" or not r["excerpts"] for r in rows):
        raise ValueError("B등급 근거가 필요합니다.")
    records = [(r["source_site"], r["source_posting_id"], r["source_position_id"],
                r["deadline"], Jsonb(r), model, str(v)) for r, v in cached(rows, model)]
    with connect() as db:
        db.execute("CREATE SCHEMA IF NOT EXISTS career_reference")
        db.execute("GRANT USAGE ON SCHEMA career_reference TO career_b, career_c")
        db.execute("""CREATE TABLE IF NOT EXISTS career_reference.skills (
            site text, posting text, position_key text, deadline date,
            payload jsonb NOT NULL, model text NOT NULL, embedding vector(1536) NOT NULL,
            current_batch boolean NOT NULL DEFAULT true,
            PRIMARY KEY(site, posting, position_key))""")
        db.execute("ALTER TABLE career_reference.skills ENABLE ROW LEVEL SECURITY")
        db.execute("GRANT SELECT ON career_reference.skills TO career_b, career_c")
        db.execute("DROP POLICY IF EXISTS team_read ON career_reference.skills")
        db.execute("""CREATE POLICY team_read ON career_reference.skills FOR SELECT
                      TO career_b, career_c USING (current_batch)""")
        previous = db.execute("SELECT count(*) AS n FROM career_reference.skills WHERE current_batch").fetchone()["n"]
        if previous and len(records) < previous * 0.8:
            raise ValueError("이전 B등급보다 20% 이상 감소했습니다. 원본 큐 누락을 확인하세요.")
        db.execute("UPDATE career_reference.skills SET current_batch=false WHERE current_batch")
        with db.cursor() as cur:
            cur.executemany("""INSERT INTO career_reference.skills
                (site,posting,position_key,deadline,payload,model,embedding)
                VALUES (%s,%s,%s,%s,%s,%s,%s::vector)
                ON CONFLICT (site,posting,position_key) DO UPDATE SET
                deadline=excluded.deadline, payload=excluded.payload, model=excluded.model,
                embedding=excluded.embedding, current_batch=true""", records)
        count = db.execute("""SELECT count(*) AS n FROM career_reference.skills
                            WHERE current_batch AND model=%s""", (model,)).fetchone()["n"]
        if count != len(rows):
            raise ValueError("B등급 저장 수 불일치")
    print("B등급 저장 및 재조회 완료", count)
