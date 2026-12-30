"""선택한 모집 직무의 요건을 지원자 프로필과 비교한다."""
import math

from agent.fit import FitEvidence, assess_fit, prepare_evidence
from agent.conditions import (
    DURATION, compare_qualification, comparison_name, technical_proof, track_for, unrestricted,
)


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
        return "unknown", "원문과 등록된 경력 범위 대조"
    if type(years) not in (int, float) or years < 0 or not math.isfinite(years):
        return "unknown", "총 경력 연수"
    if minimum is not None and years < minimum:
        return "unmet", ""
    if maximum is not None and years > maximum:
        return "unmet", ""
    return "met", ""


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


def _summarize(role, checks, fit, notes):
    if not checks:
        return f"{' '.join(role.split())}에서 해당 전형에 적용할 요건을 찾지 못했습니다."

    lines = [f"{role} 지원 요건을 비교했습니다."]
    lines.append(fit.summary())
    if fit.items:
        lines.append("직접 수행 100점, 보유 기술·관련 수강·인턴 참여 50점, 자격증 지식은 기준에 따라 50점 또는 100점. "
                     "인턴은 본인 결과물이 있으면 100점이며, 근거가 부족한 역량도 0점으로 계산합니다.")
        lines.append("")
    for item in fit.items:
        value = "0점 · 근거 부족" if item.points is None else f"{item.score}점"
        check = checks[item.check_index]
        if check["result"] == "unknown" and item.score:
            if DURATION.search(check["evidence"]):
                value = f"역량 {value} · 수행 기간은 별도 확인"
            elif item.score == 100:
                value += " · 원문 조건은 추가 확인 필요"
        lines.append(f"- {item.name} · {value} ({item.reason})")
    results = [c["result"] for c in checks if c["kind"] == "required"]
    if results:
        percent = round(_rate(results) * 100, 1)
        if fit.items:
            lines.extend(["", "직무적합도는 세부 역량의 평균이에요. 필수 요건은 한 문장에 여러 역량이 있어도 "
                          "한 건으로 세고, 기간 등 모든 조건에 근거가 있어야 충족으로 봐요.", ""])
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
    for kind, label in (("required", "필수"), ("preferred", "우대")):
        hints = [note for check, note in zip(checks, notes) if check["kind"] == kind and note]
        if hints:
            lines.append(f"{label} · 추가 확인: " + " / ".join(hints[:3]))
    # 화면은 요약의 한 줄을 한 항목으로 다룬다. 원문 줄바꿈만 접고 문단과 목록은 유지한다.
    return "\n".join(" ".join(line.split()) for line in lines)


def focused_summary(analysis, focus):
    """같은 판정에서 충족한 요건과 보완할 역량을 따로 설명한다."""
    checks, fit = analysis["checks"], analysis["fit"]
    role = analysis["sources"][0]["role"]
    lines = [f"{role} 지원 요건을 비교했습니다."]
    items = [i for i in fit["items"] if checks[i["check_index"]]["result"] != "met"]
    if focus == "met":
        met = [c for c in checks if c["result"] == "met"]
        lines.append(f"현재 이력으로 충족이 확인된 요건은 {len(met)}건이에요." if met else
                     "현재 이력만으로 충족이 확인된 요건은 없어요.")
        for check in met:
            label = "필수" if check["kind"] == "required" else "우대"
            lines.append(f"- {label} · {check['evidence']}")
        credited = [i for i in items if i["score"] > 0]
        if credited:
            lines.extend(["", "다음 역량은 적합도에 반영했어요. 해당 요건 전체를 충족하는지는 추가 확인이 필요해요."])
            lines.extend(f"- {i['name']} · {i['score']}점 ({i['reason']})" for i in credited)
    else:
        missing = [c["evidence"] for c in checks if c["kind"] == "required" and c["result"] == "unmet"]
        missing.extend(i["name"] for i in items if i["score"] == 0 and i["has_evidence"]
                       and checks[i["check_index"]]["result"] == "unknown")
        unverified = [i["name"] for i in items if i["score"] == 0 and not i["has_evidence"]]
        partial = [i["name"] for i in items if 0 < i["score"] < 100]
        if missing:
            lines.append("먼저 공고에서 필수로 지정한 다음 조건을 보완하세요.")
            lines.extend(f"- {name}" for name in missing)
        if unverified:
            lines.extend(["", "이력에서 아직 근거를 찾지 못한 역량이에요. 경험이 있다면 맡은 작업과 결과물을 적어 주세요."])
            lines.extend(f"- {name}" for name in unverified)
        if partial:
            lines.extend(["", "다음 역량은 일부 근거가 있어요. 직접 구현하거나 적용한 사례로 보완해 보세요."])
            lines.extend(f"- {name}" for name in partial)
        if not (missing or unverified or partial):
            lines.append("현재 평가에서 보완이 필요한 필수 역량은 확인되지 않았어요. 아래에서 개별 지원 조건을 확인하세요.")
    lines.extend(["", fit["summary"]])
    return "\n".join(" ".join(line.split()) for line in lines)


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

    for field in ("skills", "certificates", "projects"):
        values = profile.get(field, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            return make_reply("error", "기술, 자격증, 프로젝트는 문자열 목록으로 입력해 주세요.")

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

    def verify_years(bounds):
        return _check_years(job, bounds, profile.get("experience_years"))

    prepared = scoring_profile(profile)
    checks = []
    notes = []
    for req in requirements:
        check_years = verify_years if career == "경력" and req["kind"] == "required" else None
        result, hint = compare_qualification(req["evidence"], profile, check_years=check_years)
        label = comparison_name(req["name"], req["evidence"])
        if result == "unknown":
            result = confirmed.get((req["kind"], label, req["evidence"]), "unknown")
        if result == "unknown":
            proof = technical_proof(req["evidence"], prepared["_fit_evidence"].projects)
            if proof:
                result, hint = proof

        hint = " ".join(hint.split())
        notes.append(hint if result == "unknown" and hint != " ".join(req["evidence"].split()) else "")
        checks.append({
            "kind": req["kind"],
            "name": label,
            "evidence": req["evidence"],
            "result": result,
        })

    fit = assess_fit(checks, prepared)
    reply = make_reply("ok", _summarize(job["role"], checks, fit, notes), [source], checks)
    if include_fit:
        reply["fit"] = dict(fit.as_dict(), check_notes=notes)
    return reply
