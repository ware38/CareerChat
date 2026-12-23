"""python -m ingestion.demo [공고.json] — 임시 파일에서만 실행한다."""
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from database.connection import connect, init_demo
from ingestion.load import save_posting
from rag.jobs import get_job_detail, get_skill_stats, search_jobs


def sample():
    path = Path(__file__).resolve().parents[1] / "examples/career_api_v3/posting_format.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(source_site="demo", source_posting_id="demo-1", title="가상 신입 채용",
                source_url="https://example.org/jobs/1", is_closed=False)
    for i, job in enumerate(data["jobs"], 1):
        job["source_position_id"] = f"demo-{i}"
    return data


if __name__ == "__main__":
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig")) if len(sys.argv)>1 else sample()
    with TemporaryDirectory() as tmp, patch.dict(os.environ, {"DATABASE_URL": "sqlite:///" + tmp + "/demo.db"}):
        with connect() as db:
            init_demo(db)
        ids = save_posting(data)
        assert save_posting(data) == ids
        details = [get_job_detail(i) for i in ids]
        print("포지션", [(d["role"], d["employment_type"], len(d["requirements"])) for d in details])
        print("추천 가능", len(search_jobs("", top_k=20)))
        for tag in ("SQL", "정보처리기사"):
            print(get_skill_stats(tag))
