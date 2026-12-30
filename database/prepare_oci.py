"""PC에서 한 번만 실행한다. 서버에는 검증을 통과한 .env.oci만 전달한다."""
import argparse
import os
import re
import secrets
from urllib.parse import urlsplit

from dotenv import dotenv_values
import psycopg
from psycopg import sql

from database.check import make_url
from database.connection import ENV_PATH
from database.team_check import TABLES


OUTPUT = ENV_PATH.with_name(".env.oci")
ROLE = "career_oci"
READ = {f"public.{name}": "true" for name in TABLES}
READ.update({
    "public.documents": "doc_type = 'posting'",
    "public.certification_scores": "status = 'active'",
    "career_reference.skills": "current_batch",
})


def reader_url(admin, password):
    """세션 풀러의 프로젝트 ID만 유지하고 관리자 로그인 정보와 쿼리 옵션은 버린다."""
    p = urlsplit(admin)
    user, _, project = (p.username or "").partition(".")
    if (p.scheme not in ("postgres", "postgresql") or user != "postgres"
            or not re.fullmatch("[a-z0-9]+", project)
            or not p.password or p.port != 5432 or p.path != "/postgres"
            or not (p.hostname or "").endswith(".pooler.supabase.com")):
        raise SystemExit("프로젝트 .env의 Supabase 관리자용 세션 풀러 주소를 확인하세요.")
    return make_url(f"postgresql://{ROLE}.{project}@{p.hostname}:5432/postgres", password)


def provision(db, password):
    if db.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (ROLE,)).fetchone():
        raise SystemExit("career_oci가 이미 있습니다. 기존 .env.oci를 확인하세요. 비밀번호 변경 없음.")
    # 서버 SQL 로그에 원문 비밀번호를 남기지 않는다.
    verifier = db.pgconn.encrypt_password(password.encode(), ROLE.encode(), b"scram-sha-256")
    db.execute(sql.SQL("CREATE ROLE career_oci LOGIN PASSWORD {}").format(sql.Literal(verifier.decode())))
    db.execute("ALTER ROLE career_oci SET default_transaction_read_only = on")
    db.execute("GRANT USAGE ON SCHEMA public, extensions, career_reference TO career_oci")
    for table, condition in READ.items():
        name = sql.Identifier(*table.split("."))
        db.execute(sql.SQL("GRANT SELECT ON {} TO career_oci").format(name))
        db.execute(sql.SQL("CREATE POLICY career_oci_read ON {} FOR SELECT TO career_oci USING ({})")
                   .format(name, sql.SQL(condition)))
    permitted = db.execute("""
        SELECT count(*) FROM pg_class
        WHERE oid = ANY(%s::regclass[]) AND relrowsecurity
          AND has_table_privilege('career_oci', oid, 'SELECT')
          AND NOT has_table_privilege('career_oci', oid, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
        """, (list(READ),)).fetchone()[0]
    if permitted != len(READ):
        raise SystemExit("테이블 권한 또는 RLS 불일치. 계정 생성을 취소합니다.")


def verify(url):
    with psycopg.connect(url, sslmode="require", connect_timeout=10) as db:
        db.execute("SET TRANSACTION READ ONLY")
        db.execute("SET LOCAL search_path = public, extensions")
        if db.execute("SELECT current_user").fetchone()[0] != ROLE:
            raise SystemExit("OCI DB 계정 불일치")
        counts = db.execute("""
            SELECT (SELECT count(*) FROM posting_jobs),
                   (SELECT count(*) FROM certification_scores WHERE status='active'),
                   (SELECT count(*) FROM chunks WHERE embedding_model='text-embedding-3-small'
                     AND vector_dims(embedding)=1536 AND (embedding <=> embedding)<0.000001),
                   (SELECT count(*) FROM career_reference.skills WHERE current_batch
                     AND model='text-embedding-3-small' AND vector_dims(embedding)=1536)
            """).fetchone()
        if not all(counts):
            raise SystemExit("공고, 자격증, 벡터 중 비어 있는 자료가 있습니다. 배포 중지.")
        print("포지션 %d | 활성 자격증 %d | 공고 벡터 %d | 참고 벡터 %d" % counts)


def prepare(image):
    match = re.fullmatch(r"([a-z0-9][a-z0-9_-]*)/careerchat:([0-9a-f]{7,40})", image)
    if not match:
        raise SystemExit("이미지는 DockerHubID/careerchat:커밋해시 형식으로 지정하세요.")
    if OUTPUT.exists():
        saved = dotenv_values(OUTPUT, interpolate=False)
        if (saved.get("DOCKERHUB_USER"), saved.get("CAREERCHAT_TAG")) != match.groups():
            raise SystemExit("기존 .env.oci와 이미지가 다릅니다. 덮어쓰지 않았습니다.")
        url = saved.get("DATABASE_URL") or ""
        if (not saved.get("OPENAI_API_KEY") or not url.startswith(f"postgresql://{ROLE}.")
                or not (urlsplit(url).hostname or "").endswith(".pooler.supabase.com")):
            raise SystemExit("기존 .env.oci의 계정 또는 키를 확인하세요.")
    else:
        local = dotenv_values(ENV_PATH, interpolate=False)
        admin = local.get("DATABASE_URL") or ""
        key = os.getenv("OPENAI_API_KEY") or local.get("OPENAI_API_KEY") or ""
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", key):
            raise SystemExit("Windows의 OPENAI_API_KEY 설정을 확인하세요.")
        password = secrets.token_urlsafe(32)
        url = reader_url(admin, password)
        with psycopg.connect(admin, sslmode="require", connect_timeout=10) as db:
            provision(db, password)
            # 파일 생성이 실패하면 트랜잭션도 롤백한다. 기존 파일은 교체하지 않는다.
            with open(OUTPUT, "x", encoding="utf-8", newline="\n",
                      opener=lambda path, flags: os.open(path, flags, 0o600)) as out:
                out.write(f"DOCKERHUB_USER={match[1]}\nCAREERCHAT_TAG={match[2]}\n"
                          f"DATABASE_URL='{url}'\nOPENAI_API_KEY='{key}'\n")
        print("career_oci 생성 완료. 접속 재시도 시 같은 명령으로 검증할 수 있습니다.")
    verify(url)
    print("OCI PASS | .env.oci |", image)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--create", required=True, metavar="IMAGE", help="배포용 조회 계정과 .env.oci 생성")
    try:
        prepare(parser.parse_args().create)
    except psycopg.Error as exc:
        raise SystemExit(f"DB 확인 실패 | {type(exc).__name__} | SQLSTATE={exc.sqlstate}") from None
    except (ValueError, OSError) as exc:
        raise SystemExit(f"접속 주소 또는 파일 확인 필요 | {type(exc).__name__}") from None
