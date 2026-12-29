"""A등급 검수본 가공. 기본은 로컬 미리보기, --save는 Supabase에 누락된 역량 연결만 추가."""
import argparse
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from database.connection import connect, init_demo, run
from database.load import save_posting
from ingestion.core.common import active_issue, read
from rag.competencies import CATEGORY, codes, split_evidence
from rag.occupations import role_category
from rag.skill_match import requirement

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


def structure_preview(db):
    """로컬 SQLite 전용. 새 검수본을 불러온 뒤 같은 트랜잭션에서 다시 구성한다."""
    if not isinstance(db, sqlite3.Connection):
        raise TypeError("로컬 미리보기 전용")
    if "role_category" not in {r["name"] for r in db.execute("PRAGMA table_info(posting_jobs)")}:
        db.execute("ALTER TABLE posting_jobs ADD COLUMN role_category TEXT")
    roles = [(role_category(r["role"]), r["posting_job_id"])
             for r in db.execute("SELECT role, posting_job_id FROM posting_jobs")]
    db.executemany("UPDATE posting_jobs SET role_category=? WHERE posting_job_id=?", roles)
    db.execute("""CREATE TABLE IF NOT EXISTS job_competencies(
        id INTEGER PRIMARY KEY,
        requirement_id INTEGER NOT NULL REFERENCES requirements ON DELETE CASCADE,
        condition_group INTEGER NOT NULL,
        skill_id INTEGER NOT NULL REFERENCES skills,
        operator TEXT NOT NULL CHECK(operator IN ('AND','OR')),
        required_level TEXT NOT NULL CHECK(required_level IN ('knowledge','use','practice')),
        actions TEXT NOT NULL, concepts TEXT NOT NULL,
        action_operator TEXT NOT NULL CHECK(action_operator IN ('AND','OR')),
        review INTEGER NOT NULL CHECK(review IN (0,1)),
        UNIQUE(requirement_id,condition_group,skill_id))""")
    db.execute("""CREATE VIEW IF NOT EXISTS position_competencies AS
        SELECT jc.posting_job_id, r.kind, r.applies_to, r.evidence, s.name AS code, c.*
        FROM job_competencies c JOIN requirements r USING(requirement_id)
        JOIN job_chunks jc USING(job_chunk_id) JOIN skills s USING(skill_id)""")
    db.execute("DELETE FROM job_competencies")
    units = []
    for row in db.execute("SELECT requirement_id,evidence FROM requirements"):
        for group, part in enumerate(split_evidence(row["evidence"].strip()), 1):
            need = requirement(part)
            for skill in sorted(need.skills):
                units.append((row["requirement_id"], group, need.operator, need.level,
                              ",".join(sorted(need.actions)), ",".join(sorted(need.concepts)),
                              need.action_operator, need.review, CATEGORY, skill))
    db.executemany("INSERT OR IGNORE INTO skills(category,name) VALUES (?,?)",
                   sorted({u[-2:] for u in units}))
    db.executemany("""INSERT INTO job_competencies
        (requirement_id,condition_group,operator,required_level,actions,concepts,action_operator,review,skill_id)
        SELECT ?,?,?,?,?,?,?,?,skill_id FROM skills WHERE category=? AND name=?""", units)
    # 개수만 일치해도 잘못된 역량이나 조건이 연결될 수 있어 전체 필드를 대조한다.
    restored = db.execute("""SELECT c.requirement_id,c.condition_group,c.operator,c.required_level,
        c.actions,c.concepts,c.action_operator,c.review,s.category,c.code
        FROM position_competencies c JOIN skills s USING(skill_id)""")
    if (Counter(map(tuple, restored)) != Counter(units)
            or db.execute("PRAGMA foreign_key_check").fetchone()
            or db.execute("PRAGMA quick_check").fetchone()[0] != "ok"):
        raise ValueError("로컬 역량 연결 검증 실패")
    tagged, required, review = db.execute("""SELECT count(distinct posting_job_id),
        count(distinct case when kind='required' then posting_job_id end),
        count(distinct case when review then requirement_id end) FROM position_competencies""").fetchone()
    print(f"local roles {sum(c != 'unclassified' for c,_ in roles)}/{len(roles)} | "
          f"competencies {len(units)} | requirements {len({u[0] for u in units})}")
    print(f"구조화된 포지션 {tagged}개 | 필수 역량 포함 {required}개 | 검수할 요건 {review}개")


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
        with db:
            structure_preview(db)
        with closing(sqlite3.connect(PREVIEW)) as out:
            db.backup(out)
        print(f"local PASS | {len(pairs)} links | {PREVIEW}")


if __name__ == "__main__":
    main()
