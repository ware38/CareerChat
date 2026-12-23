"""python -m database.smoke [공고.json] | 임시 테이블에서 A 기능 점검."""
import json
import sqlite3
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import psycopg
from psycopg import sql

from database.check import TABLES
from database.connection import connect
from ingestion import load
from ingestion.demo import sample
from rag import jobs


def verify(db, data):
    with patch.object(load, "connect", lambda: nullcontext(db)), patch.object(
        jobs, "connect", lambda: nullcontext(db)
    ):
        ids = load.save_posting(data)
        again = load.save_posting(data)
        if not ids or ids != again:
            raise RuntimeError("재적재 시 포지션 ID가 변경됐습니다.")
        for jid, item in zip(ids, data["jobs"], strict=True):
            detail = jobs.get_job_detail(jid)
            def keys(reqs):
                return sorted((q["kind"], q["name"], q["evidence"]) for q in reqs)
            if not detail or keys(detail["requirements"]) != keys(item["requirements"]):
                raise RuntimeError("적재 전후 요건 불일치")
            required = sum(q["kind"] == "required" for q in detail["requirements"])
            print(detail["role"], "필수", required, "우대", len(detail["requirements"]) - required)
        print("추천 가능", len(jobs.search_jobs("", top_k=20)))
        print("정보처리기사 언급", jobs.get_skill_stats("정보처리기사")["matched"])


def main():
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig")) if len(sys.argv)>1 else sample()
    with connect() as db:
        if isinstance(db, sqlite3.Connection):
            raise SystemExit("Supabase PostgreSQL 연결을 설정하세요.")
        with db.transaction(force_rollback=True):
            db.execute("SET LOCAL search_path = pg_temp, pg_catalog, extensions")
            for name in TABLES:
                db.execute(sql.SQL("CREATE TEMP TABLE {0} (LIKE public.{0} INCLUDING ALL) ON COMMIT DROP")
                           .format(sql.Identifier(name)))
            verify(db, data)
            db.execute("""UPDATE pg_temp.chunks SET embedding=%s, embedding_model='smoke-test'
                       WHERE chunk_id=(SELECT min(chunk_id) FROM pg_temp.chunks)""",
                       (json.dumps([1.0]+[0.0]*1535),))
            row = db.execute("""SELECT embedding::text AS value FROM pg_temp.chunks
                             WHERE embedding IS NOT NULL LIMIT 1""").fetchone()
            if not row or len(json.loads(row["value"])) != 1536:
                raise RuntimeError("1536차원 벡터 저장 확인 실패")
    print("검증 완료 | 재적재·조회·벡터 1536차원 통과 | 임시 변경 롤백")


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error as exc:
        raise SystemExit(f"DB 점검 실패: {type(exc).__name__} SQLSTATE={exc.sqlstate}") from None
