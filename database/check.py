"""Supabase 연결과 CareerChat v3 구조를 읽기 전용으로 확인한다."""
from getpass import getpass
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg

from database.connection import ENV_PATH, database_url

TABLES = "companies postings posting_jobs documents chunks job_chunks requirements skills requirement_skills".split()


def make_url(template, password):
    parsed = urlsplit(template.replace("[YOUR-PASSWORD]", "").replace("[YOUR-DATABASE-PASSWORD]", ""))
    if (parsed.scheme not in ("postgres", "postgresql") or not parsed.username
            or not (parsed.hostname or "").endswith(".pooler.supabase.com")
            or parsed.port != 5432 or parsed.path != "/postgres" or not password):
        raise ValueError("Session pooler URI (5432)와 비밀번호를 확인하세요.")
    host = f"{parsed.username}:{quote(password, safe='')}@{parsed.hostname}:5432"
    return urlunsplit(("postgresql", host, parsed.path, "sslmode=require", ""))


def check(url):
    with psycopg.connect(url, connect_timeout=10, sslmode="require") as db:
        db.execute("SET TRANSACTION READ ONLY")
        version, tables, secured, vector = db.execute("""
          SELECT (SELECT extversion FROM pg_extension WHERE extname='vector'),
                 count(*), count(*) FILTER (WHERE relrowsecurity),
                 (SELECT format_type(atttypid,atttypmod) FROM pg_attribute
                  WHERE attrelid=to_regclass('public.chunks') AND attname='embedding')
          FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind='r'
          AND relname::text = ANY(%s::text[])
        """, (TABLES,)).fetchone()
        print(f"pgvector={version} tables={tables} RLS={secured} embedding={vector}")
        if not version or tables != 9 or secured != 9 or (vector or "").split(".")[-1] != "vector(1536)":
            raise SystemExit("v3 테이블과 RLS, 임베딩 열을 확인하세요.")
        print("연결 성공 | 저장된 포지션", db.execute("SELECT count(*) FROM public.posting_jobs").fetchone()[0])


def main():
    url = database_url()
    new = not url
    if new:
        local_uri = ENV_PATH.with_name(".env.pooler")
        template = (local_uri.read_text(encoding="utf-8").strip() if local_uri.is_file()
                    else getpass("Session pooler URI 붙여넣기 (입력 숨김): ").strip())
        url = make_url(template, getpass("DB 비밀번호 (입력 숨김): "))
    check(url)
    if new and not ENV_PATH.exists() and input("로컬 .env에 접속 정보를 평문 저장할까요? [y/N] ").lower() == "y":
        with ENV_PATH.open("x", encoding="utf-8") as f:
            f.write("DATABASE_URL=" + url + "\n")
        print(".env 저장 완료")


if __name__ == "__main__":
    try:
        main()
    except (psycopg.Error, ValueError, OSError) as error:
        raise SystemExit(f"연결 설정 실패 ({type(error).__name__}). URI, 비밀번호, 네트워크를 확인하세요.") from None
