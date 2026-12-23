"""검수한 시연 자료를 로컬 DB로 구성한다. --publish는 새 포지션만 Supabase에 추가한다."""
import argparse
import json
import math
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from database.connection import connect, init_demo, run
from ingestion.load import save_posting

ROOT = Path(__file__).resolve().parents[1] / "data/private/demo"
DB = ROOT / "preview.sqlite"


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def seed(db, items, cache):
    added = skipped = 0
    for item in items:
        job, = item["jobs"]
        if job["source_position_id"] != item["selected_source_position_id"]:
            raise ValueError("포지션 키 불일치")
        old = run(db, """SELECT j.posting_job_id FROM postings p JOIN posting_jobs j USING(posting_id)
            WHERE p.source_site=%s AND p.source_posting_id=%s AND j.source_position_id=%s""",
            (item["source_site"], item["source_posting_id"], job["source_position_id"])).fetchone()
        if old:
            skipped += 1
            continue
        vectors = cache["roles"][job["role"]]
        for req in job["requirements"]:
            v = vectors[req["evidence"]]
            if len(v) != 1536 or not any(v) or not all(map(math.isfinite, v)):
                raise ValueError("벡터 검수 실패")
        save_posting(item, model=cache["model"], vectors=vectors, connection=db)
        added += 1
    return added, skipped


def build():
    items, cache = read("positions.json"), read("vectors.json")
    with TemporaryDirectory(dir=ROOT) as tmp:
        target = Path(tmp) / "preview.sqlite"
        db = sqlite3.connect(target)
        try:
            db.row_factory = sqlite3.Row
            init_demo(db)
            with db:
                result = seed(db, items, cache)
                if result != (len(items), 0) or db.execute("PRAGMA foreign_key_check").fetchall():
                    raise ValueError("포지션 중복 또는 외래키 오류")
        finally:
            db.close()
        target.replace(DB)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--publish", action="store_true", help="Supabase에 누락된 포지션을 추가")
    if parser.parse_args().publish:
        import psycopg
        try:
            with connect() as db:
                if isinstance(db, sqlite3.Connection):
                    raise SystemExit("Supabase 접속 설정 필요")
                db.execute("SELECT pg_advisory_xact_lock(50481897)")
                added, skipped = seed(db, read("positions.json"), read("vectors.json"))
        except psycopg.Error as exc:
            raise SystemExit(f"DB 오류 {type(exc).__name__} {exc.sqlstate}") from None
        print("Supabase 추가", added, "기존 유지", skipped)
    else:
        print("로컬 포지션", build()[0])
