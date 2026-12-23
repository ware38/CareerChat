"""시연 및 Streamlit 추천 화면용. 결과는 합격 확률이 아닌 근거 기반 순위다."""
import re
import sqlite3
from contextlib import closing

from database.connection import connect
from ingestion.prototype import DB, read
from rag.jobs import _rows


def presets():
    if not (DB.parent / "vectors.json").exists():
        return {}
    cache = read("vectors.json")
    return {text: (cache["model"], vec) for text, vec in cache["questions"].items()}


def candidates(track, source, vector=None):
    if source == "local":
        with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            return _rows(db, {"career": track}, vector=vector)
    if source != "supabase":
        raise ValueError("지원하지 않는 데이터 소스")
    with connect() as db:
        return _rows(db, {"career": track}, active=True, vector=vector)


def tokens(text):
    return [s.strip() for s in re.split(r"[,，\n]", text) if s.strip()]


def recommend(rows, profile, *, region="전국", employment="전체", priority="직무",
              keyword="", strict=False, top_k=7):
    tags = {t.strip().casefold() for t in profile["skills"] + profile["certificates"] if t.strip()}
    ranking = []
    for row in rows:
        if employment != "전체" and row["employment_type"] != employment:
            continue
        if profile["career"] == "경력":
            years = profile.get("experience_years")
            lo, hi = row["experienced_min_years"], row["experienced_max_years"]
            if years is not None and ((lo is not None and years < lo) or (hi is not None and years > hi)):
                continue
        local = region != "전국" and (row["location"] or "").startswith(region)
        if strict and region != "전국" and not local:
            continue
        reqs = row["requirements"]
        if not reqs:
            continue
        text = keyword.strip().casefold()
        matches = [r for r in reqs if text and text in r["evidence"].casefold()]
        if text and not matches and text not in (row["company"]+" "+row["role"]).casefold():
            continue
        def overlap(r):
            return {k for k in r["keywords"] if k.casefold() in tags}
        hits = sorted(set().union(*(overlap(r) for r in reqs)))
        best = max(matches or reqs, key=lambda r: (r.get("similarity", 0), len(overlap(r))))
        similarity = best.get("similarity", 0)
        interest = min(len(hits), 4)/4
        weights = {"직무": (70,20,10), "보유 역량": (30,60,10), "근무지": (30,15,55)}[priority]
        score = weights[0]*similarity + weights[1]*interest + weights[2]*int(local)
        ranking.append(dict(row, matched=hits, local=local, best=best, rank_value=score))
    return sorted(ranking, key=lambda r: (-r["rank_value"],r["posting_job_id"]))[:top_k]
