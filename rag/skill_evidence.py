"""B등급 부분 발췌 검색 전용. 지원 자격 판정 및 기업 추천에 사용하지 않는다."""
import argparse
import math

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import json

from database.connection import connect
from rag.vectors import query_vector

FOLDER = Path("data/private/skill_index")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def documents(rows, model):
    for row in rows:
        text = row["role"] + "\n" + "\n".join(e["header"] + " " + e["evidence"] for e in row["excerpts"])
        key = sha256((model + "\n" + text).encode()).hexdigest()
        yield key, text


def cached(rows, model, folder=FOLDER):
    for row, (key, _) in zip(rows, documents(rows, model), strict=True):
        vector = read(folder / (key + ".json"))
        if len(vector) != 1536 or not any(vector) or not all(map(math.isfinite, vector)):
            raise ValueError("임베딩 캐시 손상 " + key)
        yield row, vector


def search_skill_evidence(query, limit=5, *, local=False):
    """직무와 원문 발췌가 포함된 B등급 참고 자료만 반환한다."""
    if not query.strip() or not 1 <= limit <= 20:
        raise ValueError("검색어와 1~20 사이의 결과 수가 필요합니다.")
    model, vector = query_vector(query)
    if local:
        rows = read(FOLDER / "grades.json")["rows"]
        today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
        scores = []
        for row, v in cached(rows, model):
            if not row.get("deadline") or row["deadline"] >= today:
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
