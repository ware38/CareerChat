"""공동 개발용 가상 데이터. python contracts.py 로 외부 연결 없이 확인한다."""
import json
from pathlib import Path

SAMPLE = json.loads(Path(__file__).with_name("sample_posting.json").read_text(encoding="utf-8"))
ROWS = [
    dict(posting_id=1, posting_job_id=i, company=SAMPLE["company"],
         company_size=SAMPLE["company_size"], sector=SAMPLE["sector"],
         source_url=SAMPLE["source_url"], **job)
    for i, job in enumerate(SAMPLE["jobs"], start=101)
]
PROFILE = {"major": "소프트웨어", "skills": ["SQL"], "certificates": ["SQLD"], "projects": []}


def parse_posting(raw_text: str) -> dict:
    """B가 구현하고 A가 호출한다. 실제 구현에서는 원문과 출처를 A가 결합한다."""
    if raw_text != SAMPLE["raw_text"]:
        raise ValueError("샘플 원문만 지원합니다.")
    return {k: SAMPLE[k] for k in ("company", "jobs")}


def _filter(filters):
    filters = filters or {}
    if set(filters) - {"role", "career", "company_size", "sector"}:
        raise ValueError("지원하지 않는 필터입니다.")
    return [r for r in ROWS if all(v is None or r[k] == v for k, v in filters.items())]


def search_jobs(query: str, filters: dict | None = None, top_k: int = 5) -> list[dict]:
    """A → B. 시연용 키워드 검색. 실제 구현 시 pgvector 검색으로 교체."""
    if not query.strip() or not 1 <= top_k <= 20:
        raise ValueError("검색어와 top_k를 확인하세요.")
    hits = []
    for row in _filter(filters):
        evidence = [x["evidence"] for x in row["requirements"]]
        if query.casefold() in " ".join([row["role"], *evidence]).casefold():
            hits.append({**{k: v for k, v in row.items() if k != "requirements"},
                         "excerpt": " / ".join(evidence)})
    return hits[:top_k]


def get_job_detail(posting_job_id: int) -> dict | None:
    """A → B. 선택한 모집 직무의 필수·우대 조건 전체를 반환."""
    return next((r for r in ROWS if r["posting_job_id"] == posting_job_id), None)


def get_skill_stats(skill: str, filters: dict | None = None) -> dict:
    """A → B. 공고별 모집 직무를 한 번씩 센다. 필수 또는 우대에 명시된 역량 기준."""
    rows = _filter(filters)
    count = sum(any(x["name"].casefold() == skill.casefold() for x in row["requirements"])
                for row in rows)
    return {"skill": skill, "matched": count, "total": len(rows),
            "rate": count / len(rows) if rows else None}


def chat(message: str, profile: dict, posting_job_id: int | None = None) -> dict:
    """B → C. 실제 모델을 호출하지 않는 화면 개발용 응답."""
    def response(status, answer, sources=None, checks=None, stats=None):
        return {"status": status, "answer": answer, "sources": sources or [],
                "checks": checks or [], "stats": stats}
    if not message.strip():
        return response("error", "질문을 입력해 주세요.")
    if posting_job_id is None:
        hits = search_jobs(message)
        if not hits:
            return response("no_data", "조건에 맞는 공고가 없습니다.")
        return response("ok", "관심 있는 모집 직무를 선택해 주세요.", hits)
    job = get_job_detail(posting_job_id)
    if not job:
        return response("no_data", "해당 모집 직무를 찾지 못했습니다.")
    checks = []
    for req in job["requirements"]:
        result = "met" if req["name"] in profile.get("skills", []) else "unknown"
        checks.append({**req, "result": result})
    src = {k: v for k, v in job.items() if k != "requirements"}
    src["excerpt"] = " / ".join(x["evidence"] for x in checks)
    return response("ok", job["role"] + " 직무의 필수·우대 조건을 확인해 주세요.",
                    [src], checks, get_skill_stats(job["requirements"][0]["name"], {"role": job["role"]}))


# B가 Responses API의 tools 목록에 넣어 사용할 수 있는 개별 함수 명세 예시
DETAIL_TOOL = {
    "type": "function", "name": "get_job_detail",
    "description": "선택한 공고의 모집 직무에서 필수 조건과 우대 사항 전체를 확인한다.",
    "parameters": {"type": "object",
                   "properties": {"posting_job_id": {"type": "integer", "description": "검색에서 받은 모집 직무 ID"}},
                   "required": ["posting_job_id"], "additionalProperties": False},
    "strict": True
}


if __name__ == "__main__":
    assert len(parse_posting(SAMPLE["raw_text"])["jobs"]) == 2
    assert all(r["evidence"] in SAMPLE["raw_text"] for j in ROWS for r in j["requirements"])
    assert search_jobs("SQL", {"career": "신입"})[0]["posting_job_id"] == 101
    assert search_jobs("SQL", {"role": "마케팅"}) == []
    assert get_job_detail(102)["role"] == "마케팅" and get_job_detail(999) is None
    assert get_skill_stats("SQL")["rate"] == 0.5
    assert get_skill_stats("SQL", {"sector": "공공"})["rate"] is None
    assert chat("질문", PROFILE, 999)["status"] == "no_data"
    assert chat("", PROFILE)["status"] == "error"
    out = chat("지원 조건을 알려줘", PROFILE, 101)
    assert [c["result"] for c in out["checks"]] == ["met", "unknown"]
    print(json.dumps(out, ensure_ascii=False, indent=2))
