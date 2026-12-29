"""A등급 검수본 가공. 기본은 로컬 미리보기, --save는 Supabase에 누락된 역량 연결만 추가."""
import argparse
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from database.connection import connect, init_demo, run
from database.load import save_posting
from ingestion.core.common import active_issue, read
from rag.competencies import CATEGORY, codes

PREVIEW = Path("data/private/competencies.sqlite")


def reviewed():
    jobs = {}
    for path in sorted(Path("data/processed").glob("*.reviewed.json")):
        data = read(path)
        if active_issue(data):
            continue
        for job in data["jobs"]:
            key = data["source_site"], data["source_posting_id"], job["source_position_id"]
            if key in jobs:
                raise ValueError(f"검수본 중복 {key}")
            jobs[key] = data
    if not jobs:
        raise ValueError("접수 중인 검수본이 없습니다.")
    return jobs


def expected(jobs):
    for key, data in jobs.items():
        job = next(j for j in data["jobs"] if j["source_position_id"] == key[2])
        for req in job["requirements"]:
            yield (*key, req["kind"], req["applies_to"], req["name"].strip(), req["evidence"].strip())


def links(db, jobs):
    rows = db.execute("""SELECT p.source_site,p.source_posting_id,j.source_position_id,
        r.kind,r.applies_to,r.name,r.evidence,r.requirement_id
        FROM postings p JOIN posting_jobs j USING(posting_id)
        JOIN job_chunks jc ON jc.posting_job_id=j.posting_job_id
        JOIN requirements r ON r.job_chunk_id=jc.job_chunk_id
        WHERE p.is_closed IS FALSE""")
    wanted = Counter(expected(jobs))
    actual = {}
    for row in rows:
        rid = row["requirement_id"]
        key = tuple(row[k] for k in ("source_site", "source_posting_id", "source_position_id",
                                     "kind", "applies_to", "name", "evidence"))
        if key[:3] in jobs:
            actual[rid] = key
    if Counter(actual.values()) != wanted:
        raise ValueError("DB와 검수본 요건 불일치. 변경 중단. 누락 %d / 추가 %d" %
                         (sum((wanted-Counter(actual.values())).values()),
                          sum((Counter(actual.values())-wanted).values())))
    pairs = {(rid, code) for rid, key in actual.items() for code in codes(key[-1])}
    print(f"A {len(jobs)} | requirements {len(actual)} | tagged {len({r for r,_ in pairs})} | "
          f"positions tagged {len({actual[r][:3] for r,_ in pairs})} | codes {len({c for _,c in pairs})}")
    return pairs


def stored(db):
    return {(row["requirement_id"], row["name"]) for row in run(db, """
        SELECT rs.requirement_id,s.name FROM requirement_skills rs
        JOIN skills s USING(skill_id) WHERE s.category=%s""", (CATEGORY,))}


def backfill(db, pairs):
    missing = sorted(pairs - stored(db))
    if missing:
        db.execute("""INSERT INTO skills(category,name)
            SELECT %s, unnest(%s::text[]) ON CONFLICT(category,name) DO NOTHING""",
            (CATEGORY, sorted({c for _, c in missing})))
        ids, names = zip(*missing)
        db.execute("""INSERT INTO requirement_skills(requirement_id,skill_id)
            SELECT m.rid,s.skill_id FROM unnest(%s::bigint[],%s::text[]) AS m(rid,code)
            JOIN skills s ON s.category=%s AND s.name=m.code ON CONFLICT DO NOTHING""",
            (list(ids), list(names), CATEGORY))
    if pairs - stored(db):
        raise ValueError("역량 연결 누락. 저장 취소")
    print(f"verified {len(pairs)} links | missing before {len(missing)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    jobs = reviewed()
    if args.save:
        with connect() as db:
            pairs = links(db, jobs)
            backfill(db, pairs)
        with connect() as db:
            if pairs - stored(db):
                raise ValueError("저장 후 재조회 불일치")
        print("Supabase PASS")
        return

    PREVIEW.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        init_demo(db)
        with db:
            for key, data in jobs.items():
                if key[2] == data["jobs"][0]["source_position_id"]:
                    save_posting(data, connection=db)
        pairs = links(db, jobs)
        if stored(db) != pairs:
            raise ValueError("검수본 가공 결과 불일치")
        with closing(sqlite3.connect(PREVIEW)) as out:
            db.backup(out)
        print(f"local PASS | {len(pairs)} links | {PREVIEW}")


if __name__ == "__main__":
    main()
