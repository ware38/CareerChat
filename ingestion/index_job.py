"""검수한 단일 포지션을 임베딩하고 --save 지정 시에만 DB에 저장한다."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import psycopg
from openai import APIError

from database.connection import connect, run
from ingestion.load import save_posting
from rag.jobs import _rank, get_job_detail
from rag.vectors import client, embed, model_name, prepare_vectors


def bundle(data, query, model, cache):
    digest = hashlib.sha256(json.dumps([data, query, model], sort_keys=True).encode()).hexdigest()
    if cache.is_file():
        obj = json.loads(cache.read_text(encoding="utf-8"))
        if obj["digest"] != digest:
            raise ValueError("입력, 질문 또는 모델이 변경됐습니다. 새 파일명으로 실행하세요.")
    else:
        with client() as api:
            vectors = prepare_vectors(data, api, model)
            q = embed([query], model, api)[0]
        obj = dict(digest=digest, vectors=vectors, query_vector=q)
        with cache.open("x", encoding="utf-8") as f:
            json.dump(obj, f, allow_nan=False)
    for v in [*obj["vectors"].values(), obj["query_vector"]]:
        if len(v) != 1536 or not any(v) or not all(map(math.isfinite, v)):
            raise ValueError("잘못된 캐시 벡터")
    return obj["vectors"], obj["query_vector"]


def index(data, vectors, model, query, q):
    jid, = save_posting(data, vectors=vectors, model=model)
    job = get_job_detail(jid)
    print("저장 완료 | 포지션 ID", jid, job["role"], "요건", len(job["requirements"]))
    hits = _rank(query, {"role": job["role"]}, 5, {}, (model, q))
    if not hits:
        print("현재 추천 대상 없음. 접수 기간과 마감 상태를 확인하세요.")
    for hit in hits:
        print(hit["posting_job_id"], round(hit["similarity"], 3), hit["excerpt"])
    return hits


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--query", default="정보처리기사 우대 자격증")
    parser.add_argument("--save", action="store_true", help="실제 DB에 새 포지션 저장")
    args = parser.parse_args()
    data = json.loads(args.file.read_text(encoding="utf-8-sig"))
    if len(data["jobs"]) != 1 or not data["jobs"][0]["requirements"]:
        parser.error("검수한 단일 포지션이 필요합니다.")
    job = data["jobs"][0]
    if args.save:
        with connect() as db:
            existing = run(db, """SELECT posting_job_id FROM postings JOIN posting_jobs USING(posting_id)
                WHERE source_site=%s AND source_posting_id=%s AND source_position_id=%s""",
                (data["source_site"], data["source_posting_id"], job["source_position_id"])).fetchone()
            if existing:
                parser.error(f"이미 저장된 포지션입니다. ID {existing['posting_job_id']} (갱신 생략)")
    model = model_name()
    cache = Path("data/processed") / (args.file.stem + ".vectors.json")
    cache.parent.mkdir(parents=True, exist_ok=True)
    vectors, q = bundle(data, args.query, model, cache)
    print("준비 완료", model, len(vectors), "개 | 1536차원")
    if args.save:
        index(data, vectors, model, args.query, q)


if __name__ == "__main__":
    try:
        main()
    except (psycopg.Error, APIError) as exc:
        raise SystemExit(f"연결 오류 {type(exc).__name__} {getattr(exc, 'sqlstate', '')}") from None
