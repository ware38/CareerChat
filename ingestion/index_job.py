"""검수한 단일 포지션을 임베딩하고 --save 지정 시에만 DB에 저장한다."""
import argparse
import hashlib
import json
import math
import sqlite3
from pathlib import Path

import psycopg
from openai import APIError

from database.connection import connect, run
from ingestion.load import save_posting
from rag.jobs import _rank, _rows, get_job_detail
from rag.vectors import client, embed, evidence_texts, model_name, prepare_vectors


def bundle(data, query, model, cache, *, precomputed=None):
    digest = hashlib.sha256(json.dumps([data, query, model], sort_keys=True).encode()).hexdigest()
    if cache.is_file():
        obj = json.loads(cache.read_text(encoding="utf-8"))
        if obj["digest"] != digest:
            raise ValueError("입력, 질문 또는 모델이 변경됐습니다. 새 파일명으로 실행하세요.")
    else:
        if precomputed is None:
            with client() as api:
                vectors = prepare_vectors(data, api, model)
                q = embed([query], model, api)[0]
        else:
            vectors = {ev: precomputed[t] for ev, t in evidence_texts(data).items()}
            q = precomputed[query]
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


def verify(data, model, q):
    job, = data["jobs"]
    with connect() as db:
        if not isinstance(db, sqlite3.Connection):
            db.execute("SET TRANSACTION READ ONLY")
        key = run(db, """SELECT posting_job_id FROM postings JOIN posting_jobs USING(posting_id)
            WHERE source_site=%s AND source_posting_id=%s AND source_position_id=%s""",
            (data["source_site"], data["source_posting_id"], job["source_position_id"])).fetchone()
        if not key:
            raise SystemExit("저장된 포지션이 없습니다.")
        jid = key["posting_job_id"]
        rows = run(db, """SELECT c.content,c.embedding_model,c.embedding IS NOT NULL AS present
            FROM job_chunks jc JOIN chunks c USING(chunk_id) WHERE jc.posting_job_id=%s""", (jid,)).fetchall()
        actual = _rows(db, job_id=jid)[0]["requirements"]
        ready = [r["content"] for r in rows if r["present"] and r["embedding_model"] == model]
        print("포지션 ID", jid, "| 요건", len(actual), "| 문단", len(rows), "| 모델 일치 벡터", len(ready))
        def keys(reqs):
            return sorted((r["kind"], r["applies_to"], r["name"], r["evidence"]) for r in reqs)
        if keys(actual) != keys(job["requirements"]):
            raise SystemExit("검수 파일과 DB의 요건이 다릅니다.")
        if len(ready) != len(rows) or sorted(ready) != sorted({r["evidence"].strip() for r in actual}):
            raise SystemExit("문단 또는 임베딩 누락, 모델 불일치")
        results = _rows(db, job_id=jid, vector=(model, q))[0]["requirements"]
        if len(results) != len(actual) or not all(math.isfinite(r["similarity"]) for r in results):
            raise SystemExit("벡터 검색 결과를 확인하세요.")
        best = max(results, key=lambda r: r["similarity"])
        print("검증 완료 | 포지션 내 검색 1위", round(best["similarity"], 3), best["evidence"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--query", default="정보처리기사 우대 자격증")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--save", action="store_true", help="실제 DB에 새 포지션 저장")
    mode.add_argument("--verify", action="store_true", help="기존 캐시로 저장 결과와 벡터 검색만 검증")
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
    if args.verify:
        if not cache.is_file():
            parser.error("캐시 없음. API 호출 없이 중단합니다.")
        _, q = bundle(data, args.query, model, cache)
        return verify(data, model, q)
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
