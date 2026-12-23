"""CareerChat v3 연동용 가상 데이터. Python 3.10+, 외부 호출 없음."""
import json
from pathlib import Path

SAMPLE = json.loads(Path(__file__).with_name("posting_format.json").read_text(encoding="utf-8"))
PROFILE = {"major": "소프트웨어", "gpa": 3.7, "gpa_scale": 4.5, "career": "신입",
           "experience_years": 0, "skills": ["SQL"], "certificates": ["SQLD"],
           "projects": [], "preferences": {"employment_type": ["정규직", "인턴"]}}
FIELDS = {"role", "location", "career", "employment_type", "company_size", "sector"}


def parse_posting(raw_text: str, client=None) -> dict:
    if raw_text != SAMPLE["raw_text"]:
        raise ValueError("데모는 동봉한 원문만 처리합니다.")
    return {k: SAMPLE[k] for k in ("company", "jobs")}


ROWS = [dict(posting_id=1, posting_job_id=i, company=SAMPLE["company"],
             company_size=SAMPLE["company_size"], sector=SAMPLE["sector"],
             source_url=SAMPLE["source_url"], **job)
        for i, job in enumerate(parse_posting(SAMPLE["raw_text"])["jobs"], 101)]


def _matches(row, key, value):
    return row[key] == value or (key == "career" and value in ("신입", "경력")
                                  and row[key] in ("신입·경력", "무관"))


def _filtered(filters):
    filters = filters or {}
    if filters.keys() - FIELDS:
        raise ValueError("지원하지 않는 필터")
    return [r for r in ROWS if all(v is None or _matches(r, k, v) for k, v in filters.items())]


def _source(row):
    out = {k: v for k, v in row.items() if k != "requirements"}
    out["excerpt"] = " / ".join(q["evidence"] for q in row["requirements"])
    return out


def search_jobs(query: str, filters: dict | None = None, top_k: int = 5,
                *, profile: dict | None = None) -> list[dict]:
    if type(top_k) is not int or not 1 <= top_k <= 20:
        raise ValueError("top_k는 1~20")
    prefs = (profile or {}).get("preferences", {})
    if prefs.keys() - FIELDS or any(not isinstance(v, list) for v in prefs.values()):
        raise ValueError("선호 조건은 필드별 배열로 전달하세요.")

    def score(row):
        return sum(next((len(values)-i for i, v in enumerate(values) if _matches(row, k, v)), 0)
                   for k, values in prefs.items())

    hits = [_source(r) for r in _filtered(filters)]
    hits = [r for r in hits if query.strip().casefold() in
            " ".join([r["company"], r["role"], r["excerpt"]]).casefold()]
    return sorted(hits, key=lambda r: (-score(r), r["posting_job_id"]))[:top_k]


def get_job_detail(posting_job_id: int) -> dict | None:
    return next((r for r in ROWS if r["posting_job_id"] == posting_job_id), None)


def get_skill_stats(skill: str, filters: dict | None = None) -> dict:
    rows = _filtered(filters)
    track = (filters or {}).get("career")
    count = sum(any(skill.casefold() == k.casefold() for q in r["requirements"]
                    if track not in ("신입", "경력") or q["applies_to"] in ("공통", track)
                    for k in q["keywords"]) for r in rows)
    return dict(skill=skill, matched=count, total=len(rows), rate=count/len(rows) if rows else None)


def _reply(status, answer, sources=None, checks=None, stats=None):
    return dict(status=status, answer=answer, sources=sources or [], checks=checks or [], stats=stats)


def analyze_skills(posting_job_id: int, profile: dict) -> dict:
    row = get_job_detail(posting_job_id)
    if row is None:
        return _reply("no_data", "해당 포지션이 없습니다.")
    known = {v.casefold() for key in ("skills", "certificates") for v in profile.get(key, [])}
    checks = []
    for q in row["requirements"]:
        if q["applies_to"] not in ("공통", profile.get("career")):
            continue
        result = "met" if q["name"].casefold() in known else "unknown"
        checks.append(dict(kind=q["kind"], name=q["name"], evidence=q["evidence"], result=result))
    return _reply("ok", row["role"] + " 지원 요건을 확인하세요.", [_source(row)], checks)


def chat(message: str, profile: dict, posting_job_id: int | None = None) -> dict:
    if not message.strip():
        return _reply("error", "질문을 입력해 주세요.")
    if posting_job_id is not None:
        return analyze_skills(posting_job_id, profile)
    hits = search_jobs(message, profile=profile)
    return (_reply("ok", "포지션을 선택하세요.", hits) if hits
            else _reply("no_data", "검색 결과가 없습니다."))


def build_roadmap(analysis: dict, profile: dict) -> dict:
    out = dict(status=analysis["status"], answer=analysis["answer"], steps=[], certificates=[])
    if analysis["status"] != "ok":
        return out
    if len(analysis["sources"]) != 1 or not analysis["checks"]:
        return dict(out, status="no_data", answer="먼저 포지션 한 건의 요건을 분석하세요.")
    for result, action in [("unmet", "보완"), ("unknown", "확인")]:
        for q in sorted(analysis["checks"], key=lambda item: item["kind"] != "required"):
            if q["result"] == result:
                out["steps"].append(dict(order=len(out["steps"])+1, action=action, name=q["name"]))
    out["answer"] = "준비 순서를 확인하세요." if out["steps"] else "현재 확인된 보완 항목이 없습니다."
    return out


if __name__ == "__main__":
    hits = search_jobs("", {"career": "신입"}, profile=PROFILE)
    analysis = analyze_skills(hits[0]["posting_job_id"], PROFILE)
    roadmap = build_roadmap(analysis, PROFILE)
    stats = get_skill_stats("SQL")
    assert stats["matched"] == 1 and stats["total"] == 2
    assert get_skill_stats("SQL", {"location": "부산"})["rate"] is None
    assert [c["result"] for c in analysis["checks"]] == ["met", "unknown"]
    assert roadmap["steps"] == [{"order": 1, "action": "확인", "name": "Python 프로젝트 경험"}]
    assert chat("", PROFILE)["status"] == "error" and chat("분석", PROFILE, 999)["status"] == "no_data"
    assert len(search_jobs("", {"employment_type": "정규직"})) == 1
    assert search_jobs("", profile={"preferences": {"employment_type": ["채용연계형 인턴"]}})[0]["posting_job_id"] == 102
    print(json.dumps(dict(profile=PROFILE, hits=hits, analysis=analysis, roadmap=roadmap,
                          stats=stats), ensure_ascii=False, indent=2))
