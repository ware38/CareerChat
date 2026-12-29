"""선택한 모집 직무의 요건을 지원자 프로필과 비교한다."""
import math
import re

from agent.conditions import comparison_name, track_for, unrestricted, year_bounds


ASK_CAREER = "신입과 경력 중 어느 전형으로 지원하시나요?"


def get_job_detail(posting_job_id):
    # A의 조회 모듈이 합쳐지기 전에도 모의 데이터로 테스트할 수 있게 한다.
    from rag.jobs import get_job_detail as fetch_detail

    return fetch_detail(posting_job_id)


def make_reply(status, answer, sources=None, checks=None, stats=None):
    return {
        "status": status,
        "answer": answer,
        "sources": sources or [],
        "checks": checks or [],
        "stats": stats,
    }


def _check_years(job, bounds, years):
    """근거에서 읽은 수치와 DB의 전형별 연수가 다르면 수동 확인을 요청한다."""
    minimum = job.get("experienced_min_years")
    maximum = job.get("experienced_max_years")
    if bounds != (minimum, maximum):
        return "unknown"
    if type(years) not in (int, float) or years < 0 or not math.isfinite(years):
        return "unknown"
    if minimum is not None and years < minimum:
        return "unmet"
    if maximum is not None and years > maximum:
        return "unmet"
    return "met"


def _summarize(role, checks):
    if not checks:
        return f"{role}에서 해당 전형에 적용할 요건을 찾지 못했습니다."

    lines = [f"{role} 지원 요건을 비교했습니다."]
    for kind, label in [("required", "필수"), ("preferred", "우대")]:
        items = [c for c in checks if c["kind"] == kind]
        if items:
            met = sum(c["result"] == "met" for c in items)
            unmet = sum(c["result"] == "unmet" for c in items)
            unknown = len(items) - met - unmet
            lines.append(f"{label} 요건 중 {met}건 충족, {unmet}건 미충족, {unknown}건 확인 필요입니다.")
    return "\n".join(lines)


def _profile_matches(req, profile, known):
    """선택 가능한 전공과 자격증 예시는 해당 프로필 항목에 명시된 경우에만 인정한다."""
    text = req["evidence"].strip()
    majors = re.fullmatch(r"(?:전공|전공학과)\s*[:：]\s*(.+)", text)
    if majors:
        major = profile.get("major")
        options = {m.strip().casefold() for m in majors[1].split(",")}
        return isinstance(major, str) and bool(major.strip()) and major.strip().casefold() in options
    cert = re.fullmatch(r"([^,\s]+)\s+등\s+[^,]+자격증\s*보유자", text)
    if cert:
        return any(c.strip().casefold() == cert[1].casefold() for c in profile.get("certificates", []))
    name = comparison_name(req["name"], text)
    return bool(name) and name.casefold() in known


def analyze_skills(posting_job_id: int, profile: dict) -> dict:
    """직무 한 건의 공통·지원 전형 요건을 공고 근거와 함께 v3 Reply로 반환한다."""
    if type(posting_job_id) is not int or not isinstance(profile, dict):
        return make_reply("error", "포지션 번호와 프로필을 확인해 주세요.")

    known = set()
    for field in ("skills", "certificates", "projects"):
        values = profile.get(field, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            return make_reply("error", "기술, 자격증, 프로젝트는 문자열 목록으로 입력해 주세요.")
        known.update(value.strip().casefold() for value in values)

    try:
        job = get_job_detail(posting_job_id)
    except Exception:
        return make_reply("error", "포지션을 조회하지 못했습니다. 잠시 후 다시 시도해 주세요.")

    if job is None:
        return make_reply("no_data", "해당 포지션이 없습니다.")

    source = job.copy()
    requirements = [r for r in source.pop("requirements") if not unrestricted(r["evidence"])]
    career = profile.get("career")
    if career not in ("신입", "경력") and any(track_for(req) != "공통" for req in requirements):
        source["excerpt"] = " / ".join(req["evidence"] for req in requirements)
        return make_reply("ok", ASK_CAREER, [source])
    requirements = [r for r in requirements if track_for(r) in ("공통", career)]
    source["excerpt"] = " / ".join(req["evidence"] for req in requirements)

    # 면담에서 직접 확인한 답은 같은 공고·전형·근거에만 적용한다.
    session = profile.get("_learning", {})
    confirmed = {}
    if session.get("job_id") == posting_job_id and session.get("career") == career:
        for item in session.get("answers", []):
            confirmed[(item["kind"], item["name"], item["evidence"])] = item["result"]

    checks = []
    for req in requirements:
        # Python 보유만으로 'Python 프로젝트 경험'을 충족했다고 볼 수 없다.
        bounds = year_bounds(req["evidence"])
        result = "unknown"
        if bounds and career == "경력" and req["kind"] == "required":
            result = _check_years(job, bounds, profile.get("experience_years"))
        elif not bounds and _profile_matches(req, profile, known):
            result = "met"
        label = comparison_name(req["name"], req["evidence"])
        if result == "unknown":
            result = confirmed.get((req["kind"], label, req["evidence"]), "unknown")

        checks.append({
            "kind": req["kind"],
            "name": label,
            "evidence": req["evidence"],
            "result": result,
        })

    return make_reply("ok", _summarize(job["role"], checks), [source], checks)
