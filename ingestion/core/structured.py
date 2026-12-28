"""단일 조건 구역에서 공통 요건과 경력자 전용 연차를 구분한다."""
import re

from ingestion.jobkorea import to_posting
from ingestion.core.sections import TECH, YEAR, career_source, sections, shared_years
from rag.profile import CERTIFICATE, TECH as PROFILE_TECH


MIXED = r"신입(?:·|/|및|또는|,|ㆍ)경력"
NUMBER = r"([1-9]\d?)"
RANGE = NUMBER + r"(?:(?:년(?:이상|↑)?)?[~～\-–]|년이상(?=\d+년이하))" + NUMBER + r"년(?:이하|↓)?"
MARK = r"[ㆍ•▪●▶✓■□·*]"


def evidence_lines(body):
    """구조가 명확한 목록의 줄바꿈만 복구하고 근거는 원문 그대로 보존한다."""
    lines = [s.strip() for s in body.splitlines() if s.strip()]
    if re.fullmatch(r"\s*-\s*[^-\n]*경력[^\n]*년\s*이상[ \t]*\r?\n\([^()\n]+등\)\s*", body):
        yield body.strip().lstrip("-").strip()
        return
    bullets = list(re.finditer(r"(?m)^[ \t]*[ㆍ•▪●]", body))
    standalone = not bullets and lines and lines[0] in ("·", "▶")
    if standalone:
        bullets = list(re.finditer(r"(?m)^[ \t]*" + lines[0] + r"[ \t]*(?=\r?$)", body))
    broken = any(len(s) == 1 and not re.fullmatch(MARK, s)
                 or s.endswith((",", "및", "또는", "("))
                 or s in ("경력 :", "학력 :", "경력:", "학력:") for s in lines)
    if re.search(r"경력[ \t]*\r?\n[ \t]*무관[ \t]*(?:\r?\n|$)", body):
        if not bullets or body[:bullets[0].start()].strip():
            raise ValueError("경력무관 줄바꿈 확인")
        broken = True
    if bullets and not body[:bullets[0].start()].strip() and (broken or standalone):
        for i, marker in enumerate(bullets):
            end = bullets[i+1].start() if i+1 < len(bullets) else len(body)
            ev = body[marker.end():end].strip()
            if not ev or re.search(r"(?m)^\s*(?:[-▶✓■□*]|스킬|자격요건|우대사항|필요 스킬|직무내용|근무지|담당업무)", ev):
                raise ValueError("목록 경계 확인")
            yield ev
        return
    # 분리된 표제와 바로 다음 값은 원본의 공백과 줄바꿈을 그대로 유지한다.
    for match in re.finditer(
            r"(?m)^[ \t]*(?:[ㆍ•▪●-][ \t]*)?(?:경력|학력)[ \t]*(?:\r?\n[ \t]*)?[:：][ \t]*"
            r"\r?\n[ \t]*(?![ \tㆍ•▪●▶※-])[^\r\n]+|^[^\r\n]+", body):
        yield match[0].strip().lstrip("ㆍ•▪●-").strip()


def career_text(text):
    return re.sub(r"\s", "", text).lstrip("·*▶✓■□")


def explicit_track(text):
    value = career_text(text)
    value = re.sub(r"\((?:대리|사원|주임)~(?:과장|대리|차장)급\)$", "", value)
    value = re.sub(r"^경력[:：](?=신입|경력)", "", value)
    mixed = re.fullmatch(MIXED + r"(?:직)?(.*)", value)
    if mixed:
        suffix = mixed[1]
        if suffix in ("", "자", "무관", "(연수무관)", "모두지원가능", "지원가능"):
            return "신입·경력", None, None
        if suffix.startswith("(") and suffix.endswith(")"):
            suffix = suffix[1:-1]
        lower = re.fullmatch(NUMBER + r"년(?:이상|↑)", suffix)
        if lower:
            return "신입·경력", int(lower[1]), None
        upper = re.fullmatch(r"(?:최대" + NUMBER + r"년|" + NUMBER + r"년(?:이하|이내))", suffix)
        if upper:
            return "신입·경력", None, int(upper[1] or upper[2])
    else:
        match = re.fullmatch(r"([가-힣A-Za-z]{0,24})경력[:：]?(.*)", value)
        if not match or re.search(r"신입|무관|예외|또는|우대|제외|대체|혹은|미만|경력", match[1]):
            return None
        suffix = match[2]
        upper = re.fullmatch(NUMBER + r"년(?:이하|↓)(?:이신분|인분)?", suffix)
        if upper:
            return "경력", None, int(upper[1])
    span = re.fullmatch(RANGE + r"(?:[,，]학력무관)?", suffix)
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
    if not re.search(r"(?m)^[ \tㆍ•▪●-]*" + re.escape(ev) + r"[ \t\r]*$", raw):
        return False
    other = career_source(raw.replace(ev, "", 1))
    # 정규직 채용 인원 뒤에 명시한 수습기간은 지원자의 경력 기간이 아니다.
    other = re.sub(r"(?m)^[ \t]*정규직\s*\d+명[ \t]*\(수습[ \t]*\d{1,2}개월\)", "", other)
    if YEAR.search(other) or re.search(r"\d+\s*개월|신입\s*(?:만|전용|불가)|경력\s*(?:만|필수|무관)", other):
        return False
    if expected[0] == "경력":
        return "신입" not in other
    scope = "경력" if expected[1:] != (None, None) else "공통"
    return row["applies_to"] == scope and any(
        r["kind"] == "required" and r["applies_to"] == "공통" for r in job["requirements"])


def track(text):
    minimum = shared_years(text)
    if minimum:
        return "경력", minimum, None
    explicit = explicit_track(text)
    if explicit:
        return explicit
    value = career_text(text)
    value = re.sub(r"\((?:대리|사원|주임)~(?:과장|대리|차장)급\)$", "", value)
    value = re.sub(r"^경력[:：](?=신입$|경력)", "", value)
    value = value.replace(":", "").replace("：", "")
    if re.fullmatch(r"(?:(?:학력|성별|연령)[,·/ㆍ]|학력및)*경력무관(?:[,·/ㆍ]?신입(?:지원)?가능|\(신입가능\))?", value):
        return "무관", None, None
    if re.fullmatch(r"[가-힣A-Za-z,·]{1,35}경력(?:자|보유자|보유하신분|이있으신분|필수)", value) and not re.search(
            "무관|우대|선호|신입|또는|혹은|제외|대체|예외|경력.*경력|불필요|운전경력", value):
        return "경력", None, None
    if re.fullmatch(r"경력무관(?:\(신입(?:도)?(?:지원)?가능\)|[I|]신입지원가능|\(관련학위필수\))?", value):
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
        for ev in evidence_lines(body):
            if not ev:
                continue
            normalized = " ".join(ev.split())
            if (not 2 <= len(normalized) <= 240 or re.search(
                    r"근무\s*(?:조건|환경)|고용\s*조건|정규직\s*전환|공통\s*사항|[○0-9]\s*명|"
                    r"^(?:스킬|포지션|개인|인턴|계약직|정규직|모집부문|근무시간)$|^\?|"
                    r"복지|복리|급여|연봉|근무지|근무시간|근무형태|수습기간|채용절차|지원방법|"
                    r"전형절차|모집인원|모집직급|인재상|이런 분을 찾|마감일|접수기간|담당업무|채용조건|면접일|https?://|"
                    r"^(?:및|또는|혹은|단,|※|\[)|(?:및|또는|혹은|[,/:：])$|[ㆍ•]", normalized.replace("신입ㆍ경력", "신입·경력"))
                    or ev.count("(") != ev.count(")")):
                raise ValueError("구역 경계 또는 문장 연결 확인")
            if (kind == "required" and re.search("우대|선호|필수아님", career_text(ev))
                    or kind == "preferred" and re.search("필수|신입|지원자격", career_text(ev))):
                raise ValueError("필수·우대 혼재")
            scope = "공통"
            if kind == "required" and re.search("신입|경력", career_text(ev)):
                parsed = track(ev)
                if not parsed:
                    raise ValueError("경력 표현 확인")
                tracks.append(parsed)
                if parsed[0] == "신입·경력" and parsed[1:] != (None, None):
                    scope = "경력"
            words = {m[0] for pattern in (CERTIFICATE, PROFILE_TECH, TECH)
                     for m in pattern.finditer(ev)}
            reqs.append(dict(kind=kind, applies_to=scope, evidence=ev,
                             name=ev if "\n" not in ev else normalized, keywords=sorted(words)))
        if len(reqs) == before:
            raise ValueError("빈 조건 구역")
    if len(tracks) != 1:
        raise ValueError("단일 경력 조건 미확인")
    career, minimum, maximum = tracks[0]
    if career == "경력":
        outside = re.sub(r"경력직(?=\s*(?:채용|모집|\d+\s*명))", "", outside)
    outside = re.sub(r"이력서\s*\(필수\)|워드파일 필수|증빙서류 제출 필수|신입사원교육", "", outside)
    if (re.search(r"필수|우대|선호|지원자격|자격요건\s*[:：]|경력\s*무관|경력직|경력자", outside)
            or ("신입" in outside and career not in ("신입", "신입·경력"))
            or (career == "신입" and "경력" in outside)):
        raise ValueError("구역 외 조건 확인")
    job = dict(location=None, career=career, experienced_min_years=minimum,
               experienced_max_years=maximum, requirements=reqs)
    if (career == "신입·경력" or maximum is not None) and not verified_track(raw, job):
        raise ValueError("전형별 공통 요건 또는 경력 범위 확인")
    return to_posting(draft, lambda _: dict(company=draft["company"], jobs=[job]))
