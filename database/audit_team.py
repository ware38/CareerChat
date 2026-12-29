"""관리자 PC에서 로컬 검수본과 A/B/C의 실제 조회 결과를 읽기 전용으로 비교한다."""
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import psycopg
from dotenv import dotenv_values

from database.connection import ENV_PATH, database_url, run
from database.team_check import verify
from rag.vectors import model_name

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
            result[key] = {(r["kind"], r["applies_to"], r["evidence"].strip())
                           for r in job["requirements"]}
    if not result:
        raise ValueError("유효한 로컬 검수본 없음")
    return result


def snapshot(db, today, model):
    rows = run(db, """
        SELECT p.source_site,p.source_posting_id,j.source_position_id,j.posting_job_id,
               r.kind,r.applies_to,r.evidence,ch.chunk_id,
               CASE WHEN ch.embedding IS NOT NULL AND ch.embedding_model=%s
                         AND ch.content=r.evidence AND strpos(d.raw_text,r.evidence)>0 THEN 1 ELSE 0 END
        FROM postings p JOIN posting_jobs j USING(posting_id)
        LEFT JOIN job_chunks jc ON jc.posting_job_id=j.posting_job_id
        LEFT JOIN chunks ch ON ch.chunk_id=jc.chunk_id
        LEFT JOIN documents d ON d.document_id=ch.document_id
        LEFT JOIN requirements r ON r.job_chunk_id=jc.job_chunk_id
        WHERE p.is_closed IS FALSE AND (p.application_start IS NULL OR p.application_start<=%s)
          AND (p.deadline IS NULL OR p.deadline>=%s)
        """, (model, today, today))
    seen, links, ids = defaultdict(set), defaultdict(set), {}
    for site, posting, position, jid, kind, track, evidence, cid, ok in rows:
        key = site, posting, position
        ids[key] = jid
        requirement = kind, track, evidence
        seen[key].add(requirement)
        # 불일치한 연결도 남겨 유효한 연결 하나와 섞인 중복을 발견한다.
        links[key, requirement].add(cid if ok else None)
    return dict(seen), dict(links), ids


def check(label, data, local):
    seen, links, ids = data
    missing = local.keys() - seen.keys()
    extra = seen.keys() - local.keys()
    changed = {k for k in local.keys() & seen.keys() if seen[k] != local[k]}
    invalid = set()
    verified = 0
    for key, requirements in local.items():
        for requirement in requirements:
            chunks = links.get((key, requirement), ())
            if len(chunks) == 1 and None not in chunks:
                verified += 1
            else:
                invalid.add(key)
    print(f"{label} | 접수 중 {len(ids)}개 | 검수본 외 {len(extra)}개 | 검수본 누락 {len(missing)}개 | "
          f"요건 불일치 {len(changed)}개 | 벡터 연결 오류 {len(invalid)}개 포지션 | "
          f"검수본 원문·모델 일치 벡터 {verified}개")
    problems = missing | changed | invalid
    if problems:
        print("확인할 공고 번호", ", ".join(sorted({k[1] for k in problems})[:8]))
    return not problems


def main():
    today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    local = expected(ENV_PATH.parent / "data" / "processed", today)
    print(f"한국 날짜 {today} | 로컬 접수 중 {len(local)}개 | 요건 {sum(map(len, local.values()))}개")
    results = {}
    ok = True
    for label, path in [("A", None), *FILES.items()]:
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
                results[label] = snapshot(db, today, model_name())
                ok &= check(label, results[label], local)
        except (psycopg.Error, OSError, ValueError, SystemExit) as exc:
            print(label, "확인 실패", type(exc).__name__, getattr(exc, "sqlstate", None) or "")
            ok = False
    if not ok or any(result != results["A"] for result in results.values()):
        raise SystemExit("확인 필요 | 계정 연결·권한 또는 데이터 차이를 확인하세요.")
    print("통과 | A·B·C의 접수 중 포지션 ID, 요건 및 유효 벡터 연결 일치")


if __name__ == "__main__":
    main()
