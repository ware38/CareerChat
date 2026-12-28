"""검수 목록과 임베딩 캐시를 대조하고 --save 시 한 번에 저장한다."""
import argparse
import hashlib
import json
import math
import sqlite3
from datetime import date, datetime
from pathlib import Path

import psycopg

from database.connection import connect, init_demo, run
from ingestion.jobkorea import KST
from ingestion.load import save_posting
from rag.jobs import _rows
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


def active_issue(data):
    today = datetime.now(KST).date()
    if data.get("is_closed") is True or (data.get("deadline") and date.fromisoformat(data["deadline"]) < today):
        return "closed"
    if data.get("application_start") and date.fromisoformat(data["application_start"]) > today:
        return "future"
    if data.get("is_closed") is not False:
        return "unknown"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def batch(model, collection="backend"):
    if not collection.isidentifier():
        raise ValueError("잘못된 검수 목록 이름")
    manifest = read(Path("data/private") / f"{collection}_review.json")
    folder = "p03" if collection == "backend" else collection
    query_text = manifest.get("query", "백엔드 개발 Kubernetes")
    items = {}
    for entry in manifest["positions"]:
        name = entry["file"]
        if Path(name).name != name or not name.endswith(".reviewed.json"):
            raise ValueError("검수 파일명 확인 필요")
        data = read(Path("data/processed") / name)
        job, = data["jobs"]
        key = data["source_site"], data["source_posting_id"], job["source_position_id"]
        if key in items or key[2] != data["selected_source_position_id"]:
            raise ValueError("포지션 ID 확인 필요")
        cache = Path("data/private") / folder / name
        if not cache.is_file():
            raise ValueError(f"임베딩 캐시 누락 {name}")
        vectors, query = bundle(data, query_text, model, cache)
        if set(vectors) != {r["evidence"] for r in job["requirements"]}:
            raise ValueError("근거와 벡터 불일치")
        items[key] = data, vectors, query
    counts = (len(items), sum(len(v) for _, v, _ in items.values()))
    expected = (9, 126) if collection == "backend" else (manifest["count"], manifest["vectors"])
    if not items or counts != expected:
        raise ValueError("검수 규모 불일치")
    return items


def publish(db, items, model, verify_only=False):
    for key, (data, vectors, query) in items.items():
        found = run(db, """SELECT posting_job_id FROM postings JOIN posting_jobs USING(posting_id)
            WHERE source_site=%s AND source_posting_id=%s AND source_position_id=%s""", key).fetchone()
        if found:
            jid = found["posting_job_id"]
        elif verify_only:
            raise ValueError(f"저장 누락 {key}")
        else:
            jid, = save_posting(data, vectors=vectors, model=model, connection=db)
        job, = data["jobs"]
        actual, = _rows(db, job_id=jid)
        for field in ("role", "location", "employment_type", "experienced_min_years", "experienced_max_years", "career"):
            expected = "신입·경력" if field == "career" and job[field] == "무관" else job[field]
            if actual[field] != expected:
                raise ValueError(f"포지션 불일치 {jid} {field}")
        def normalized(reqs):
            return sorted((r["kind"], r["name"], r["applies_to"], r["evidence"],
                           sorted(r["keywords"])) for r in reqs)
        if normalized(actual["requirements"]) != normalized(job["requirements"]):
            raise ValueError(f"요건 불일치 {jid}")
        hits, = _rows(db, job_id=jid, vector=(model, query))
        scores = [r["similarity"] for r in hits["requirements"]]
        if len(scores) != len(vectors) or not all(map(math.isfinite, scores)):
            raise ValueError(f"벡터 검색 실패 {jid}")
        print(jid, job["role"], len(scores), round(max(scores), 3), flush=True)


def batches(model, names, *, active_only=False):
    items = {}
    for name in dict.fromkeys(names):
        current = batch(model, name)
        if items.keys() & current.keys():
            raise ValueError(f"배치 간 포지션 중복 확인 필요: {name}")
        items.update(current)
    if active_only:
        keep = {}
        for key, item in items.items():
            issue = active_issue(item[0])
            if issue:
                print("제외", key[1], issue)
            else:
                keep[key] = item
        if not keep:
            raise ValueError("접수 중인 포지션이 없습니다.")
        return keep
    return items


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true")
    parser.add_argument("--active-only", action="store_true",
                        help="마감·접수 전·상태 미확인 공고를 제외하고 검증 및 저장")
    parser.add_argument("--collection", action="append", help="여러 배치를 함께 검증할 때 반복 지정")
    args = parser.parse_args()
    model = model_name()
    names = list(dict.fromkeys(args.collection or ["backend"]))
    items = batches(model, names, active_only=args.active_only)
    if args.save:
        if any(active_issue(data) for data, _, _ in items.values()):
            raise SystemExit("마감 또는 접수 상태 미확인 공고 포함. 검수 목록을 다시 생성하세요.")
    if not args.save:
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        init_demo(db)
        publish(db, items, model)
        publish(db, items, model, verify_only=True)
        print("임시 DB 검증 통과 |", len(items), "개 포지션 |",
              sum(len(v) for _, v, _ in items.values()), "개 벡터")
        return
    with connect() as db:
        if not isinstance(db, psycopg.Connection):
            raise ValueError("PostgreSQL 연결 필요")
        db.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
        publish(db, items, model)
    with connect() as db:
        db.execute("SET TRANSACTION READ ONLY")
        publish(db, items, model, verify_only=True)
    print(", ".join(names), "저장 및 재조회 완료 |", len(items), "개 포지션 |",
          sum(len(v) for _, v, _ in items.values()), "개 벡터")


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error as exc:
        raise SystemExit(f"PostgreSQL 오류 {type(exc).__name__} {exc.sqlstate or ''}") from None
