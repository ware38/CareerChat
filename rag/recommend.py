"""시연 및 Streamlit 추천 화면용. 결과는 합격 확률이 아닌 근거 기반 순위다."""
import json
import sqlite3
from contextlib import closing

from database.connection import DEMO_DB, connect
from rag.jobs import _rows, similarity_order
from rag.occupations import role_match
from rag.chat.intent import role_key


def presets():
    path = DEMO_DB.with_name("vectors.json")
    if not path.is_file():
        return {}
    cache = json.loads(path.read_text(encoding="utf-8"))
    return {text: (cache["model"], vec) for text, vec in cache["questions"].items()}


def candidates(track, source, vector=None, *, sizes=False):
    def read_rows(db):
        rows = _rows(db, {"career": track}, active=source == "supabase", vector=vector)
        if sizes:
            from rag.statistics import fill_sizes
            fill_sizes(db, rows)
        return rows
    if source == "local":
        with closing(sqlite3.connect(DEMO_DB.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            return read_rows(db)
    if source != "supabase":
        raise ValueError("지원하지 않는 데이터 소스")
    with connect() as db:
        return read_rows(db)


def eligible(row, filters):
    track = filters.get("track")
    if track in ("신입", "경력") and row.get("career") in ("신입", "경력") and row["career"] != track:
        return False
    employment = filters.get("employment", "전체")
    if employment != "전체" and row["employment_type"] != employment:
        return False
    region = filters.get("region", "전국")
    if not filters.get("prefer") and region != "전국" and not (row["location"] or "").startswith(region):
        return False
    if track == "경력" and filters.get("years") is not None:
        years = filters["years"]
        lo, hi = row.get("experienced_min_years"), row.get("experienced_max_years")
        if (lo is not None and years < lo) or (hi is not None and years > hi):
            return False
    return True


def rank_jobs(rows, filters, *, offline_role=None):
    """벡터 검색에서는 공고 제목과 무관하게 모든 조건 충족 후보를 비교한다."""
    candidates = [row for row in rows if eligible(row, filters)]
    if offline_role and offline_role != "전체":
        roles = offline_role.split(" / ")
        candidates = [row for row in candidates if any(
            role_match(role, row["role"], role_key) for role in roles)]
    return similarity_order(candidates)
