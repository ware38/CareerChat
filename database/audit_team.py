"""관리자 PC에서 로컬 검수본과 A/B/C의 실제 조회 결과를 읽기 전용으로 비교한다."""
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import psycopg
from dotenv import dotenv_values

from database.connection import ENV_PATH, database_url, run
from database.team_check import verify
from rag.competencies import codes
from rag.skill_evidence import ACTIVE_REFERENCES
from rag.vectors import JOB_DIMENSIONS, model_name

FILES = {user: ENV_PATH.with_name(".env." + user) for user in ("career_b", "career_c")}


def expected(folder, today):
    result = {}
    for path in folder.glob("*.reviewed.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if (data.get("is_closed") is not False or
                (data.get("application_start") or today) > today or
                (data.get("deadline") or today) < today):
            continue
        for job in data["jobs"]:
            key = data["source_site"], data["source_posting_id"], job["source_position_id"]
            if key in result:
                raise ValueError(f"중복된 검수 포지션 {key}")
            result[key] = {(r["kind"], r["applies_to"], r["name"].strip(), r["evidence"].strip())
                           for r in job["requirements"]}
            if not result[key] or len(result[key]) != len(job["requirements"]):
                raise ValueError(f"요건 누락 또는 중복 {key}")
    if not result:
        raise ValueError("유효한 로컬 검수본 없음")
    return result


def snapshot(db, today, model):
    # 자기 자신과의 코사인 거리가 0에 가까워야 한다. 영벡터는 이 검사를 통과하지 못한다.
    rows = run(db, """
        SELECT p.source_site,p.source_posting_id,j.source_position_id,j.posting_job_id,
               r.kind,r.applies_to,r.name,r.evidence,ch.chunk_id,
               CASE WHEN ch.embedding IS NOT NULL AND ch.embedding_model=%s
                         AND vector_dims(ch.embedding)=%s AND (ch.embedding <=> ch.embedding)<0.000001
                         AND ch.content=r.evidence AND strpos(d.raw_text,r.evidence)>0 THEN 1 ELSE 0 END,
               ARRAY(SELECT s.name FROM requirement_skills rs JOIN skills s USING(skill_id)
                     WHERE rs.requirement_id=r.requirement_id AND s.category='competency')
        FROM postings p JOIN posting_jobs j USING(posting_id)
        LEFT JOIN job_chunks jc ON jc.posting_job_id=j.posting_job_id
        LEFT JOIN chunks ch ON ch.chunk_id=jc.chunk_id
        LEFT JOIN documents d ON d.document_id=ch.document_id
        LEFT JOIN requirements r ON r.job_chunk_id=jc.job_chunk_id
        WHERE p.is_closed IS FALSE AND (p.application_start IS NULL OR p.application_start<=%s)
          AND (p.deadline IS NULL OR p.deadline>=%s)
        """, (model, JOB_DIMENSIONS, today, today))
    seen, links, ids, tags = defaultdict(set), defaultdict(set), {}, {}
    for site, posting, position, jid, kind, track, name, evidence, cid, ok, skills in rows:
        key = site, posting, position
        ids[key] = jid
        requirement = kind, track, name, evidence
        seen[key].add(requirement)
        tags[key, requirement] = set(skills)
        # 불일치한 연결도 남겨 유효한 연결 하나와 섞인 중복을 발견한다.
        links[key, requirement].add(cid if ok else None)
    return dict(seen), dict(links), ids, tags


def check(label, data, local):
    seen, links, ids, tags = data
    missing = local.keys() - seen.keys()
    extra = seen.keys() - local.keys()
    changed = {k for k in local.keys() & seen.keys() if seen[k] != local[k]}
    invalid = set()
    verified = tagged = tag_changes = 0
    for key, requirements in local.items():
        for requirement in requirements:
            stored = tags.get((key, requirement), set())
            tagged += len(stored)
            tag_changes += stored != set(codes(requirement[-1]))
            chunks = links.get((key, requirement), ())
            if len(chunks) == 1 and None not in chunks:
                verified += 1
            else:
                invalid.add(key)
    print(f"{label} | 접수 중 {len(ids)}개 | 검수본 외 {len(extra)}개 | 검수본 누락 {len(missing)}개 | "
          f"요건 불일치 {len(changed)}개 | 벡터 연결 오류 {len(invalid)}개 포지션 | "
          f"유효 벡터 {verified}개 | 역량 연결 {tagged}개")
    if tag_changes:
        # 채점은 원문을 다시 해석하므로 사전 변경에 따른 태그 차이는 별도로 보고한다.
        print(f"{label} | 주의 · 현재 역량 코드와 다른 요건 {tag_changes}개")
    problems = missing | changed | invalid
    if problems:
        print("확인할 공고 번호", ", ".join(sorted({k[1] for k in problems})[:8]))
    return not problems


def supporting_data(db, today, model, label):
    """건수가 같아도 계정별로 보이는 점수나 B등급 포지션이 다르면 구분한다."""
    scores = set(run(db, """SELECT cert_id,cert_name,skill_id,score,status
                            FROM public.certification_scores"""))
    active = [row for row in scores if row[-1] == "active"]
    valid = sum(bool(name and skill and score in (50, 100)) for _, name, skill, score, _ in active)
    references = set()
    invalid = 0
    for site, posting, position, ok in run(db, f"""
        SELECT s.site,s.posting,s.position_key,
               s.model=%s AND vector_dims(s.embedding)=%s AND (s.embedding <=> s.embedding)<0.000001
               AND s.payload->>'grade'='B' AND jsonb_array_length(s.payload->'excerpts')>0
        {ACTIVE_REFERENCES}""", (model, JOB_DIMENSIONS, today)):
        references.add((site, posting, position))
        invalid += not ok
    print(f"{label} | 자격증 매핑 {len(scores)}행 · 활성 {len(active)}행 · 오류 {len(active)-valid}행 | "
          f"B등급 {len(references)}개 · 오류 {invalid}개")
    if not active or valid != len(active) or not references or invalid:
        raise ValueError("자격증 또는 B등급 참고 자료 확인 필요")
    return scores, references


def main():
    today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    local = expected(ENV_PATH.parent / "data" / "processed", today)
    print(f"한국 날짜 {today} | 로컬 접수 중 {len(local)}개 | 요건 {sum(map(len, local.values()))}개")
    results = {}
    ok = True
    model = model_name()
    for label, path in [("A", None), *FILES.items()]:
        stage = "연결·권한"
        try:
            url = database_url() if path is None else dotenv_values(path, interpolate=False).get("DATABASE_URL")
            if not url:
                raise ValueError("접속 파일 누락")
            with psycopg.connect(url, connect_timeout=8, sslmode="require") as db:
                if path is None:
                    db.execute("SET TRANSACTION READ ONLY")
                else:
                    verify(db, label)
                db.execute("SET LOCAL search_path = public, extensions")
                stage = "공고·역량·벡터"
                jobs = snapshot(db, today, model)
                ok &= check(label, jobs, local)
                stage = "자격증·B등급"
                results[label] = jobs, supporting_data(db, today, model, label)
        except (psycopg.Error, OSError, ValueError, SystemExit) as exc:
            print(label, stage, "확인 실패", type(exc).__name__, getattr(exc, "sqlstate", None) or "")
            ok = False
    for label, result in results.items():
        if "A" in results and result != results["A"]:
            print(label, "A와 조회 결과 불일치")
            ok = False
    if not ok:
        raise SystemExit("확인 필요 | 계정 연결·권한 또는 데이터 차이를 확인하세요.")
    print("통과 | A·B·C 포지션·요건·벡터 연결·역량 태그·자격증 점수·B등급 목록 일치")


if __name__ == "__main__":
    main()
