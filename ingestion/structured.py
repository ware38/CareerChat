"""단일 조건 구역에서 공통 요건과 경력자 전용 연차를 구분한다."""
import re

from ingestion.jobkorea import to_posting
from ingestion.sections import TECH, YEAR, sections
from rag.profile import CERTIFICATE, TECH as PROFILE_TECH


MIXED = r"신입(?:·|/|및|또는|,|ㆍ)경력"
NUMBER = r"([1-9]\d?)"
RANGE = NUMBER + r"(?:년(?:이상)?)?[~～\-–]" + NUMBER + r"년(?:이하)?"


def explicit_track(text):
    value = re.sub(r"\s", "", text)
    value = re.sub(r"^경력[:：](?=신입|경력)", "", value)
    mixed = re.fullmatch(MIXED + r"(?:직)?(.*)", value)
    if mixed:
        suffix = mixed[1]
        if suffix in ("", "무관", "(연수무관)", "모두지원가능", "지원가능"):
            return "신입·경력", None, None
        if suffix.startswith("(") and suffix.endswith(")"):
            suffix = suffix[1:-1]
        lower = re.fullmatch(NUMBER + r"년(?:이상|↑)", suffix)
        if lower:
            return "신입·경력", int(lower[1]), None
    else:
        match = re.fullmatch(r"([가-힣A-Za-z]{0,24})경력[:：]?(.*)", value)
        if not match or re.search(r"신입|무관|예외|또는|우대|제외|대체|혹은|미만|경력", match[1]):
            return None
        suffix = match[2]
        upper = re.fullmatch(NUMBER + r"년(?:이하|↓)", suffix)
        if upper:
            return "경력", None, int(upper[1])
    span = re.fullmatch(RANGE, suffix)
    if span and int(span[1]) <= int(span[2]):
        return ("신입·경력" if mixed else "경력"), int(span[1]), int(span[2])


def verified_track(raw, job):
    """새 표기 예외는 단 하나의 필수 원문 행과 경력 필드가 모두 일치할 때만 허용."""
    rows = [r for r in job["requirements"] if r["kind"] == "required"
            and re.search("신입|경력", r["evidence"])]
    if len(rows) != 1:
        return False
    row, = rows
    ev = row["evidence"]
    expected = explicit_track(ev)
    if not expected or expected != (job["career"], job["experienced_min_years"], job["experienced_max_years"]):
        return False
    if not any(line.strip().lstrip("ㆍ•▪●-").strip() == ev for line in raw.splitlines()):
        return False
    other = raw.replace(ev, "", 1)
    if YEAR.search(other) or re.search(r"\d+\s*개월|신입\s*(?:만|전용|불가)|경력\s*(?:만|필수|무관)", other):
        return False
    if expected[0] == "경력":
        return "신입" not in other
    scope = "경력" if expected[1] is not None else "공통"
    return row["applies_to"] == scope and any(
        r["kind"] == "required" and r["applies_to"] == "공통" for r in job["requirements"])


def track(text):
    explicit = explicit_track(text)
    if explicit:
        return explicit
    value = re.sub(r"\s", "", text)
    value = re.sub(r"^경력[:：](?=신입$|경력)", "", value)
    value = value.replace(":", "").replace("：", "")
    if re.fullmatch(r"경력무관(?:\(신입(?:도)?(?:지원)?가능\))?", value):
        return "무관", None, None
    if value in ("신입", "신입사원"):
        return "신입", None, None
    if value in ("경력", "경력직"):
        return "경력", None, None
    years = re.search(r"(?<![\d.~～-])([1-9]\d?)년(?:이상|↑)", value)
    if years and "경력" in value and not re.search(
            r"미만|이하|개월|신입|무관|또는|혹은|예외|제외|면제|대체|준하|선호|우대|불필요|[~～]", value):
        return "경력", int(years[1]), None


def structured(draft):
    raw = draft["raw_text"]
    blocks = list(sections(raw))
    if [k for k, _, _ in blocks] not in (["required"], ["required", "preferred"]):
        raise ValueError("복수 전형 또는 구역 순서 확인")
    outside = raw
    reqs, tracks = [], []
    for kind, header, body in blocks:
        outside = outside.replace(header + body, "\n", 1)
        before = len(reqs)
        for line in body.splitlines():
            ev = line.strip().lstrip("ㆍ•▪●-").strip()
            if not ev:
                continue
            if (not 2 <= len(ev) <= 240 or re.search(
                    r"근무\s*(?:조건|환경)|고용\s*조건|정규직\s*전환|공통\s*사항|[○0-9]\s*명|"
                    r"^(?:스킬|포지션|개인|인턴|계약직|정규직|모집부문|근무시간)$|^\?|"
                    r"복지|복리|급여|연봉|근무지|근무시간|근무형태|수습기간|채용절차|지원방법|"
                    r"전형절차|모집인원|마감일|접수기간|담당업무|채용조건|면접일|https?://|"
                    r"^(?:및|또는|혹은|단,|※|\[)|(?:및|또는|혹은|[,/:：])$|[ㆍ•]", ev.replace("신입ㆍ경력", "신입·경력"))
                    or ev.count("(") != ev.count(")")):
                raise ValueError("구역 경계 또는 문장 연결 확인")
            if (kind == "required" and re.search("우대|선호|필수 아님", ev)
                    or kind == "preferred" and re.search("필수|신입|지원자격", ev)):
                raise ValueError("필수·우대 혼재")
            scope = "공통"
            if kind == "required" and re.search("신입|경력", ev):
                parsed = track(ev)
                if not parsed:
                    raise ValueError("경력 표현 확인")
                tracks.append(parsed)
                if parsed[0] == "신입·경력" and parsed[1] is not None:
                    scope = "경력"
            words = {m[0] for pattern in (CERTIFICATE, PROFILE_TECH, TECH)
                     for m in pattern.finditer(ev)}
            reqs.append(dict(kind=kind, applies_to=scope, evidence=ev,
                             name=ev, keywords=sorted(words)))
        if len(reqs) == before:
            raise ValueError("빈 조건 구역")
    if len(tracks) != 1:
        raise ValueError("단일 경력 조건 미확인")
    career, minimum, maximum = tracks[0]
    if (re.search(r"필수|우대|선호|지원자격|자격요건\s*[:：]|경력\s*무관|경력직|경력자", outside)
            or ("신입" in outside and career not in ("신입", "신입·경력"))
            or (career == "신입" and "경력" in outside)):
        raise ValueError("구역 외 조건 확인")
    job = dict(location=None, career=career, experienced_min_years=minimum,
               experienced_max_years=maximum, requirements=reqs)
    if (career == "신입·경력" or maximum is not None) and not verified_track(raw, job):
        raise ValueError("전형별 공통 요건 또는 경력 범위 확인")
    return to_posting(draft, lambda _: dict(company=draft["company"], jobs=[job]))
