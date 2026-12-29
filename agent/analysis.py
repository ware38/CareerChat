"""선택한 모집 직무의 요건을 지원자 프로필과 비교한다."""
import math
import re

from agent.fit import FitEvidence, assess_fit, prepare_evidence
from agent.conditions import (certificate_key, certificate_requirement, comparison_name,
                              track_for, unrestricted, year_bounds)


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


def required_match_rate(checks: list[dict], *, after_one_improvement: bool = False) -> float | None:
    """전형 필터를 거친 v3 checks에서 필수 충족 비율(0~1)을 구한다. 대상이 없으면 None.

    확인 필요도 분모에 남긴다. 모의 계산은 미충족 필수 한 건만 충족으로 가정하며
    원래 판정은 변경하지 않는다.
    """
    results = [c["result"] for c in checks if c["kind"] == "required"]
    return _rate(results, after_one_improvement=after_one_improvement)


def _rate(results, *, after_one_improvement=False):
    if not results:
        return None

    met = results.count("met")
    if after_one_improvement and "unmet" in results:
        met += 1
    return met / len(results)


def _summarize(role, checks, fit):
    if not checks:
        return f"{role}에서 해당 전형에 적용할 요건을 찾지 못했습니다."

    lines = [f"{role} 지원 요건을 비교했습니다."]
    lines.append(fit.summary())
    if fit.items:
        lines.append("직접 수행 100점, 보유 기술·관련 수강·인턴 참여 50점, 자격증 지식은 기준에 따라 50점 또는 100점. "
                     "인턴은 본인 결과물이 있으면 100점이며, 근거가 부족한 역량도 0점으로 계산합니다.")
    for item in fit.items:
        value = "0점 · 근거 부족" if item.points is None else f"{item.score}점"
        lines.append(f"- {item.name} · {value} ({item.reason})")
    results = [c["result"] for c in checks if c["kind"] == "required"]
    if results:
        percent = round(_rate(results) * 100, 1)
        lines.append(
            f"필수 요건 충족률 {percent:g}% · 필수 {len(results)}건 중 "
            f"{results.count('met')}건 충족, 미충족 {results.count('unmet')}건, "
            f"확인 필요 {results.count('unknown')}건"
        )
        for result, label in (("unmet", "미충족"), ("unknown", "확인 필요")):
            evidence = [c["evidence"] for c in checks if c["kind"] == "required" and c["result"] == result]
            if evidence:
                lines.append(f"필수 · {label}: " + " / ".join(evidence[:3]))
        if "unmet" in results:
            projected = _rate(results, after_one_improvement=True)
            lines.append(f"미충족 필수 요건 1건을 충족하면 예상 필수 요건 충족률 {round(projected * 100, 1):g}%입니다.")

    preferred = [c["result"] for c in checks if c["kind"] == "preferred"]
    if preferred:
        lines.append(
            f"우대 요건 중 {preferred.count('met')}건 충족, {preferred.count('unmet')}건 미충족, "
            f"{preferred.count('unknown')}건 확인 필요입니다."
        )
    return "\n".join(lines)


def _profile_matches(req, profile, known):
    """선택 가능한 전공과 자격증 예시는 해당 프로필 항목에 명시된 경우에만 인정한다."""
    text = req["evidence"].strip().lstrip("*ㆍ•- ").strip()
    majors = re.fullmatch(r"(?:전공|전공학과)\s*[:：]\s*(.+)", text)
    if majors:
        major = profile.get("major")
        options = {m.strip().casefold() for m in majors[1].split(",")}
        return isinstance(major, str) and bool(major.strip()) and major.strip().casefold() in options
    title = certificate_requirement(text)
    if title:
        return any(certificate_key(c) == title for c in profile.get("certificates", []))
    cert = re.fullmatch(r"([^,\s]+)\s+등\s+[^,]+자격증\s*보유자", text)
    if cert:
        return any(c.strip().casefold() == cert[1].casefold() for c in profile.get("certificates", []))
    # 기존 수집본에는 '정보처리 기사 자격증 보유'처럼 자격명 중간에 공백이 있다.
    held = re.fullmatch(r"(.+?)\s*자격증\s*보유자?", text)
    if held:
        title = "".join(held[1].split()).casefold()
        return any("".join(c.split()).casefold() == title for c in profile.get("certificates", []))
    name = comparison_name(req["name"], text)
    return bool(name) and name.casefold() in known


def scoring_profile(profile):
    """기본·예비 후보가 공유할 근거를 요청용 복사본에만 넣는다."""
    if isinstance(profile.get("_fit_evidence"), FitEvidence):
        return profile
    prepared = dict(profile, _fit_evidence=prepare_evidence(profile))
    if profile.get("certificates") and "_cert_scores" not in profile:
        from rag.jobs import certificate_scores
        prepared["_cert_scores"] = certificate_scores(profile["certificates"])
    return prepared


def analyze_skills(posting_job_id: int, profile: dict, *, job=None, include_fit=False) -> dict:
    """기본 응답은 v3. 로드맵은 include_fit=True로 같은 평가의 세부 근거를 받는다."""
    if type(posting_job_id) is not int or not isinstance(profile, dict):
        return make_reply("error", "포지션 번호와 프로필을 확인해 주세요.")

    known = set()
    for field in ("skills", "certificates", "projects"):
        values = profile.get(field, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            return make_reply("error", "기술, 자격증, 프로젝트는 문자열 목록으로 입력해 주세요.")
        known.update(value.strip().casefold() for value in values)

    try:
        if job is None:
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

    fit = assess_fit(checks, scoring_profile(profile))
    reply = make_reply("ok", _summarize(job["role"], checks, fit), [source], checks)
    if include_fit:
        reply["fit"] = fit.as_dict()
    return reply
