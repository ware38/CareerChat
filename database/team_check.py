"""Check one CareerChat team login without using the admin environment."""
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from dotenv import dotenv_values


# 팀원에게 이 파일만 전달해도 실행되도록 기본 스키마 목록은 여기에 둔다.
TABLES = "companies postings posting_jobs documents chunks job_chunks requirements skills requirement_skills".split()


def verify(db, role):
    db.execute("SET TRANSACTION READ ONLY")
    if db.execute("SELECT current_user").fetchone()[0] != role:
        raise SystemExit("접속한 계정이 다릅니다.")
    rows = db.execute("""
        SELECT relrowsecurity, has_table_privilege(oid, 'SELECT'),
               has_table_privilege(oid, 'INSERT'), has_table_privilege(oid, 'UPDATE'),
               has_table_privilege(oid, 'DELETE,TRUNCATE,REFERENCES,TRIGGER')
        FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind='r'
        AND relname::text = ANY(%s::text[])
    """, (TABLES,)).fetchall()
    if len(rows) != len(TABLES) or any(row != (True, True, True, True, False) for row in rows):
        raise SystemExit("테이블 또는 권한 설정을 A에게 확인해 주세요.")
    for table in TABLES:
        db.execute(psycopg.sql.SQL("SELECT * FROM {} LIMIT 0").format(psycopg.sql.Identifier("public", table)))
    count = db.execute("SELECT count(*) FROM public.posting_jobs").fetchone()[0]
    print(f"{role} 연결 성공 | 테이블 {len(TABLES)}개 조회·추가·수정 가능 | 삭제 불가 | 조회된 포지션 {count}개")


def main():
    root = Path(__file__).resolve().parent
    files = [root / name for name in (".env.career_b", ".env.career_c", ".env")]
    found = [p for p in files if p.is_file()]
    if len(found) != 1:
        raise SystemExit("이 폴더에 본인용 접속 파일 한 개만 넣어 주세요.")
    url = dotenv_values(found[0], interpolate=False).get("DATABASE_URL") or ""
    parts = urlsplit(url)
    role = (parts.username or "").split(".")[0]
    if (role not in ("career_b", "career_c") or not parts.password
            or parts.hostname != "aws-0-ap-northeast-2.pooler.supabase.com" or parts.port != 5432):
        raise SystemExit("CareerChat 팀원용 접속 파일을 확인해 주세요.")
    with psycopg.connect(url, connect_timeout=10, sslmode="require") as db:
        verify(db, role)


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error as exc:
        raise SystemExit(f"연결 실패 | {type(exc).__name__} | SQLSTATE={exc.sqlstate}") from None
    except (OSError, ValueError):
        raise SystemExit("접속 파일과 네트워크를 확인해 주세요.") from None
