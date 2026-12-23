"""기존 CareerChat B/C 계정에 한해 v3 데이터 입력과 수정을 허용한다."""
import secrets
from urllib.parse import urlsplit

import psycopg
from dotenv import dotenv_values
from psycopg import sql

from database.check import TABLES
from database.connection import database_url
from database.readers import FILES, USERS, check_access, template
from database.team_check import verify


def apply(db):
    if db.execute("SELECT current_user").fetchone()[0] != "postgres":
        raise SystemExit("관리자 계정이 필요합니다.")
    for user in USERS:
        info = db.execute("""
          SELECT rolcanlogin, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole,
                 has_schema_privilege(oid, 'public', 'CREATE')
          FROM pg_roles WHERE rolname=%s
        """, (user,)).fetchone()
        if info != (True, False, False, False, False, False):
            raise SystemExit(f"{user} 계정 또는 기존 권한을 확인하세요.")
        check_access(db, user)
    for table in TABLES:
        rel = sql.Identifier("public", table)
        db.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE ON {} TO career_b, career_c").format(rel))
        for action, conditions in (("insert", "WITH CHECK (true)"),
                                   ("update", "USING (true) WITH CHECK (true)")):
            policy = sql.Identifier("careerchat_team_" + action)
            db.execute(sql.SQL("DROP POLICY IF EXISTS {} ON {}").format(policy, rel))
            db.execute(sql.SQL("CREATE POLICY {} ON {} FOR {} TO career_b, career_c {}")
                       .format(policy, rel, sql.SQL(action.upper()), sql.SQL(conditions)))
    for user in USERS:
        check_access(db, user, edit=True)


def main():
    admin = database_url()
    if not admin:
        raise SystemExit("관리자 .env가 필요합니다.")
    urls = {}
    for user in USERS:
        url = dotenv_values(FILES[user], interpolate=False).get("DATABASE_URL") or ""
        expected = urlsplit(template(admin, user))
        actual = urlsplit(url)
        if (not actual.password or actual.username != expected.username
                or actual.hostname != expected.hostname or actual.port != expected.port
                or actual.path != expected.path):
            raise SystemExit(f"{user} 파일과 관리자 프로젝트가 일치하지 않습니다.")
        urls[user] = url
    with psycopg.connect(admin, sslmode="require", connect_timeout=10) as db:
        apply(db)
    print("권한 변경 커밋 완료. 개별 접속 확인 중...")
    for user, url in urls.items():
        with psycopg.connect(url, sslmode="require", connect_timeout=10) as db:
            verify(db, user)
            db.rollback()
            with db.transaction(force_rollback=True):
                # 기존 데이터와 자동 증가 ID를 건드리지 않고 테스트 행만 롤백한다.
                key = -1 - secrets.randbits(60)
                db.execute("INSERT INTO public.companies(company_id,name) VALUES (%s,'test')", (key,))
                changed = db.execute("UPDATE public.companies SET name='ok' WHERE company_id=%s RETURNING name",
                                     (key,)).fetchone()
                if changed != ("ok",):
                    raise SystemExit(f"{user} RLS 쓰기 검증 실패")
    print("B/C 편집 권한 검증 완료")


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error as exc:
        raise SystemExit(f"DB 오류 {type(exc).__name__} SQLSTATE={exc.sqlstate}") from None
    except (OSError, ValueError):
        raise SystemExit("로컬 접속 파일을 확인하세요.") from None
