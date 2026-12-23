"""python -m database.readers — 관리자 PC에서 한 번 실행. 재실행은 검증만 한다."""
import re
import secrets
from urllib.parse import urlsplit

import psycopg
from psycopg import sql

from database.check import TABLES, make_url
from database.connection import ENV_PATH, database_url

USERS = ("career_b", "career_c")
FILES = {user: ENV_PATH.with_name(".env." + user) for user in USERS}


def template(admin, user):
    parsed = urlsplit(admin)
    if not re.fullmatch(r"postgres\.[a-z0-9]+", parsed.username or ""):
        raise ValueError("관리자 Session pooler 주소를 확인하세요.")
    ref = parsed.username.split(".")[1]
    return f"postgresql://{user}.{ref}@{parsed.hostname}:{parsed.port}/postgres"


def check_access(db, user, *, edit=False):
    rows = db.execute("""
        SELECT relname, relrowsecurity,
               has_table_privilege(%s, oid, 'SELECT'),
               has_table_privilege(%s, oid, 'INSERT'),
               has_table_privilege(%s, oid, 'UPDATE'),
               has_table_privilege(%s, oid, 'DELETE,TRUNCATE,REFERENCES,TRIGGER')
        FROM pg_class WHERE relnamespace='public'::regnamespace
        AND relkind='r' AND relname::text = ANY(%s::text[])
        """, (user, user, user, user, TABLES)).fetchall()
    modes = {(i, u) for _, _, _, i, u, _ in rows}
    if (len(rows) != len(TABLES) or any(not rls or not read or extra for _, rls, read, _, _, extra in rows)
            or modes not in ({(True, True)}, {(False, False)})
            or (edit and modes != {(True, True)})):
        raise SystemExit(f"{user}: 테이블 9개, RLS 또는 권한 검증 실패")
    return modes == {(True, True)}


def create(db, urls):
    for user in USERS:
        role = sql.Identifier(user)
        password = secrets.token_urlsafe(30)
        verifier = db.pgconn.encrypt_password(password.encode(), user.encode(), b"scram-sha-256")
        db.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
            role, sql.Literal(verifier.decode())))
        urls[user] = make_url(urls[user], password)
    readers = sql.SQL(", ").join(map(sql.Identifier, USERS))
    db.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(readers))
    for table in TABLES:
        relation = sql.Identifier("public", table)
        db.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(relation, readers))
        db.execute(sql.SQL("CREATE POLICY careerchat_team_read ON {} FOR SELECT TO {} USING (true)")
                   .format(relation, readers))
    for user in USERS:
        check_access(db, user)
    for user in USERS:
        with FILES[user].open("x", encoding="utf-8") as f:
            f.write("DATABASE_URL=" + urls[user] + "\n")


def main():
    admin = database_url()
    if not admin:
        raise SystemExit("관리자 .env를 먼저 설정하세요.")
    urls = {user: template(admin, user) for user in USERS}
    with psycopg.connect(admin, sslmode="require", connect_timeout=10) as db:
        existing = db.execute("SELECT rolname FROM pg_roles WHERE rolname::text=ANY(%s::text[])",
                              (list(USERS),)).fetchall()
        if existing or any(path.exists() for path in FILES.values()):
            if len(existing) != 2 or not all(p.is_file() for p in FILES.values()):
                raise SystemExit("기존 역할 또는 파일이 일부 있습니다. 덮어쓰지 않고 중단합니다.")
            for user in USERS:
                saved = FILES[user].read_text(encoding="utf-8").strip()
                if not saved.startswith("DATABASE_URL="):
                    raise SystemExit("기존 설정 파일 형식을 확인하세요.")
                saved = saved.split("=", 1)[1]
                if make_url(urls[user], urlsplit(saved).password or "") != saved:
                    raise SystemExit("기존 파일이 현재 프로젝트와 일치하지 않습니다.")
                urls[user] = saved
            print("기존 계정을 변경하지 않고 검증합니다.")
        else:
            create(db, urls)
    for user in USERS:
        with psycopg.connect(urls[user], sslmode="require", connect_timeout=10) as db:
            db.execute("SET TRANSACTION READ ONLY")
            if db.execute("SELECT current_user").fetchone()[0] != user:
                raise SystemExit("접속 역할 불일치")
            editing = check_access(db, user)
            for table in TABLES:
                db.execute(sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier("public", table)))
            print(f"{user} 접속 성공 | 테이블 9개 |", "조회·추가·수정" if editing else "조회 전용")
    print("검증 완료. .env.career_b와 .env.career_c를 각각 해당 담당자에게만 전달하세요.")


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error as exc:
        raise SystemExit(f"DB 오류 {type(exc).__name__} SQLSTATE={exc.sqlstate}. 비밀번호는 공유하지 마세요.") from None
    except (OSError, ValueError) as exc:
        raise SystemExit(f"설정 오류 {type(exc).__name__}. 기존 파일을 확인하세요.") from None
