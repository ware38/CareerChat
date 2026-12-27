"""B등급 부분 발췌 검색 전용. 지원 자격 판정 및 기업 추천에 사용하지 않는다."""
import argparse
import math

from database.connection import connect
from ingestion.grades import FOLDER, active_issue, documents, read
from rag.vectors import model_name, query_vector


def cached(rows, model, folder=FOLDER):
    for row, (key, _) in zip(rows, documents(rows, model), strict=True):
        vector = read(folder / (key + ".json"))
        if len(vector) != 1536 or not any(vector) or not all(map(math.isfinite, vector)):
            raise ValueError("임베딩 캐시 손상 " + key)
        yield row, vector


def publish(rows):
    from psycopg.types.json import Jsonb

    if not rows or any(r["grade"] != "B" or not r["excerpts"] for r in rows):
        raise ValueError("B등급 근거가 필요합니다.")
    model = model_name()
    records = [(r["source_site"], r["source_posting_id"], r["source_position_id"],
                r["deadline"], Jsonb(r), model, str(v)) for r, v in cached(rows, model)]
    with connect() as db:
        db.execute("CREATE SCHEMA IF NOT EXISTS career_reference")
        db.execute("GRANT USAGE ON SCHEMA career_reference TO career_b, career_c")
        db.execute("""CREATE TABLE IF NOT EXISTS career_reference.skills (
            site text, posting text, position_key text, deadline date,
            payload jsonb NOT NULL, model text NOT NULL, embedding vector(1536) NOT NULL,
            current_batch boolean NOT NULL DEFAULT true,
            PRIMARY KEY(site, posting, position_key))""")
        db.execute("ALTER TABLE career_reference.skills ENABLE ROW LEVEL SECURITY")
        db.execute("GRANT SELECT ON career_reference.skills TO career_b, career_c")
        db.execute("DROP POLICY IF EXISTS team_read ON career_reference.skills")
        db.execute("""CREATE POLICY team_read ON career_reference.skills FOR SELECT
                      TO career_b, career_c USING (current_batch)""")
        previous = db.execute("SELECT count(*) AS n FROM career_reference.skills WHERE current_batch").fetchone()["n"]
        if previous and len(records) < previous * 0.8:
            raise ValueError("이전 B등급보다 20% 이상 감소했습니다. 원본 큐 누락을 확인하세요.")
        db.execute("UPDATE career_reference.skills SET current_batch=false WHERE current_batch")
        with db.cursor() as cur:
            cur.executemany("""INSERT INTO career_reference.skills
                (site,posting,position_key,deadline,payload,model,embedding)
                VALUES (%s,%s,%s,%s,%s,%s,%s::vector)
                ON CONFLICT (site,posting,position_key) DO UPDATE SET
                deadline=excluded.deadline, payload=excluded.payload, model=excluded.model,
                embedding=excluded.embedding, current_batch=true""", records)
        count = db.execute("""SELECT count(*) AS n FROM career_reference.skills
                            WHERE current_batch AND model=%s""", (model,)).fetchone()["n"]
        if count != len(rows):
            raise ValueError("B등급 저장 수 불일치")
    print("B등급 저장 및 재조회 완료", count)


def search_skill_evidence(query, limit=5, *, local=False):
    """직무와 원문 발췌가 포함된 B등급 참고 자료만 반환한다."""
    if not query.strip() or not 1 <= limit <= 20:
        raise ValueError("검색어와 1~20 사이의 결과 수가 필요합니다.")
    model, vector = query_vector(query)
    if local:
        rows = read(FOLDER / "grades.json")["rows"]
        scores = []
        for row, v in cached(rows, model):
            if not active_issue(dict(row, is_closed=False)):
                score = math.sumprod(v, vector) / (math.hypot(*v) * math.hypot(*vector))
                scores.append(dict(row, score=score))
        return sorted(scores, key=lambda r: -r["score"])[:limit]
    with connect() as db:
        result = db.execute("""SELECT payload, 1 - (embedding <=> %s::vector) AS score
            FROM career_reference.skills s
            WHERE current_batch AND model=%s
              AND (deadline IS NULL OR deadline >= (now() AT TIME ZONE 'Asia/Seoul')::date)
              AND NOT EXISTS (SELECT 1 FROM public.postings p JOIN public.posting_jobs j USING(posting_id)
                WHERE p.source_site=s.site AND p.source_posting_id=s.posting
                  AND j.source_position_id=s.position_key)
            ORDER BY score DESC LIMIT %s""", (str(vector), model, limit))
        return [dict(r["payload"], score=r["score"]) for r in result]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("query")
    parser.add_argument("--local", action="store_true")
    args = parser.parse_args()
    for item in search_skill_evidence(args.query, local=args.local):
        print("B등급 참고용", round(item["score"], 3), item["role"], item["source_url"])
        for excerpt in item["excerpts"]:
            print(excerpt["header"], excerpt["evidence"])
