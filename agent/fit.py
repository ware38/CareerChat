"""필수 역량별 준비도. 원문 기반 v3 자격 판정과 분리해서 계산한다."""
import re
from dataclasses import dataclass
from typing import NamedTuple

from agent.conditions import (
    DURATION, TRAINING, UNCERTAIN, certificate_key, compare_qualification, has_certificate_requirement,
    project_clauses, split_personal_condition, system_project_level, training_only,
)
from rag.competencies import split_evidence
from rag.skill_match import OTHER_PERSON, Requirement, matches, matches_context, parse, requirement


@dataclass(frozen=True)
class Competency:
    name: str
    points: int | None
    reason: str
    check_index: int
    evidence: str

    @property
    def score(self) -> int:
        # 미입력과 명시적 경험 없음은 근거 표시만 다르다.
        return self.points if self.points is not None else 0

    def as_dict(self):
        """같은 원문에서 분리한 역량들은 같은 checks 인덱스를 갖는다."""
        need = requirement(self.evidence)
        return dict(check_index=self.check_index, name=self.name, evidence=self.evidence,
                    score=self.score, has_evidence=self.points is not None, reason=self.reason,
                    skills=sorted(need.skills), actions=sorted(need.actions),
                    concepts=sorted(need.concepts), action_operator=need.action_operator,
                    operator=need.operator, level=need.level, review=need.review,
                    duration=bool(DURATION.search(self.evidence)))


@dataclass(frozen=True)
class JobFit:
    items: list[Competency]

    @property
    def rate(self) -> float | None:
        if not self.items:
            return None
        return sum(item.score for item in self.items) / (100 * len(self.items))

    def as_dict(self):
        return dict(rate=self.rate, summary=self.summary(), items=[item.as_dict() for item in self.items])

    def summary(self):
        if not self.items:
            return "직무적합도 산정 보류 · 필수 요건에서 평가할 역량을 찾지 못했습니다."
        count = sum(item.points is not None for item in self.items)
        summary = f"직무적합도 {round(self.rate * 100, 1):g}% · 필수 역량 {len(self.items)}개 중 {count}개 근거 확인"
        missing = len(self.items) - count
        return summary + (f", 역량 근거 확인 필요 {missing}건" if missing else "")


# 지원 자격은 checks에서 별도로 판정한다. 프로젝트로 학력이나 경력 연수를 대체하지 않는다.
TRAINING_COMPLETION = re.compile(r"(?:(?<!대)학원|교육\s*과정|부트캠프)\s*(?:수료|이수)(?:자|하신\s*분)?\s*(?:필수)?$")
ELIGIBILITY = re.compile(
    r"학력|대졸|졸업|전공|학위|재학|지원\s*자격\s*제한|결격|출장|신원|병역|국적|운전면허|"
    r"운전\s*가능|근무\s*가능|입사\s*가능|제출|어학\s*점수|경력\s*[:：]?\s*(?:신입|경력|무관|무경험)|"
    r"\d+\s*(?:년|개월)\s*(?:이상|이하|미만|초과|[↑↓~])|^\s*경력\s*[:：]|"
    r"경력.{0,20}\d+\s*년|\d+\s*년.{0,15}경력|신입\s*[·/]\s*경력|신입\s*전형|졸업|병역"
)
FRAGMENT = re.compile(r"(?:기본|기초|관련|전문)?\s*(?:지식|경험|역량|이해도?)\s*(?:보유|필수|우대|필요)?[.]?")
# 수강 자체를 부정한 경우와 수강 후 실무 경험이 없다고 밝힌 경우를 구분한다.
NO_TRAINING = re.compile(
    r"(?<![가-힣])미\s*(?:수강|수료|이수)|"
    r"(?:강의|강좌|수강|교육|학습|공부|수업|수료|이수|부트캠프)(?:을|를|은|는)?\s*"
    r"(?:(?:경험|이력|한\s*적)?\s*(?:이|은|도)?\s*(?:없|전무)|신청|"
    r"(?:안|못)(?:\s|해|했|함|$)|하지|할|하려|하고\s*싶)"
)
ACTION = re.compile(r"구현|개발|설계|구축|작성|분석|배포|운영|관리|제작|실습|수행|사용|활용|구성|적용|연동|처리")
ABSENT = re.compile(r"(?:경험|학습|수강|사용|활용|해\s*본\s*적)\s*(?:이|은|도)?\s*(?:없|전무)|안\s*해봤")


def _clean(text):
    return " ".join(text.casefold().split()).lstrip("·ㆍ•* -").rstrip(".")


def _has(text, keyword):
    # JavaScript를 Java로, GitHub 주소를 Git 실습으로 세지 않는다.
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(keyword) + r"(?![a-z0-9+#])", text))


def _subject(text):
    """기술·작업명과 요구 동작을 분리한다. 표시용 원문은 바꾸지 않는다."""
    text = re.sub(r"\s*(?:필수|우대)$", "", text)
    text = re.sub(r"\s*(?:경험자?|보유자?|가능자?|역량|능력|기본\s*지식|기초\s*지식)$", "", text).strip()
    text = re.sub(r"\s*(?:기본\s*지식|기초\s*지식|\bos)$", "", text)
    text = re.sub(r"버전\s*관리\s*(?:사용|활용)?", "관리", text)
    found = ACTION.search(text)
    topic = text[:found.start()] if found else text
    topic = re.sub(r"\s*(?:기반|관련|환경|프로젝트|실무|버전|버젼|을|를|를 이용한|을 이용한)$", "", topic.strip())
    return topic.strip(), ACTION.findall(text)


def _tasks(projects):
    for project in projects:
        for clause in project_clauses(project):
            clause = _clean(clause)
            if clause:
                yield clause


NO_INTERNSHIP = re.compile(
    r"인턴(?:십)?(?:\s*(?:근무|활동|경험|이력|한\s*적|경력))?(?:은|는|을|를|이|도)?\s*"
    r"(?:없|전무|미경험|안\s*(?:했|해|함)|하지\s*않|못\s*했)|인턴\s*미경험"
)
DELIVERABLE = re.compile(
    r"구현|구축|제작|배포|작성|완성|출시|제출|납품|수상|"
    r"결과물\s*(?:있|보유)|산출물\s*(?:있|보유)|(?:모듈|서비스|서버|앱|기능|api)\s*(?:을|를)?\s*개발"
)


def _internship(entry):
    """근무 기간 대신 지원자가 밝힌 결과물로 실습 참여와 직접 수행을 구별한다."""
    if NO_INTERNSHIP.search(entry):
        return 0, "관련 인턴 경험 없음 명시"
    if re.search(r"인턴(?:십)?(?:으로|에|을|은|는)?\s*(?:지원|희망|준비|예정|계획|모집|할\s*예정|탈락|모르겠)", entry):
        return None, "인턴 수행 여부 확인 필요"
    if (DELIVERABLE.search(entry) and not UNCERTAIN.search(entry)
            and not re.search(r"보조|참관|결과물만\s*열람", entry)):
        return 100, "관련 인턴 결과물"
    return 50, "관련 인턴 참여 · 결과물 미확인"


_GIT_MANAGEMENT = re.compile(
    r"(?<![a-z0-9])git(?:hub|lab|\s*\(git(?:hub|lab)\))?(?![a-z0-9])"
    r"(?:으로|로|에서|을|를)?\s*(?:(?:사용|활용|이용)(?:한|해|해서|하여)\s*)?"
    r"(?:직접\s*)?(?:형상|버전)(?:을)?\s*관리"
)


def _partial_knowledge(need, text, actual, entry):
    """도구 사용과 일부 작업은 지식으로만 인정한다. 협업이나 전체 작업을 대신하지 않는다."""
    if (need.skills == {"git", "collaboration"} and not need.review
            and _GIT_MANAGEMENT.search(entry) and not OTHER_PERSON.search(entry)
            and not re.search(r"예시|가정|https?://|하지\s*못|하지\s*않", entry)):
        return "Git 형상관리 경험 · 협업 근거 확인 필요"
    if (need.action_operator != "AND" or len(need.actions) < 2
            or not re.search(r"이해(?!관계)|지식", text)
            or re.search(r"경험|실무|경력|인턴|프로젝트|\d+\s*(?:년|개월)", text)):
        return None
    done = need.actions & actual.actions
    if (not done or not matches_context(need, actual)
            or not re.search(r"직접|수행|담당|경험|했|하였|해\s*본|완료", entry)):
        return None
    missing = need.actions - done
    return f"{'·'.join(sorted(done))} 수행 · 지식 인정, {'·'.join(sorted(missing))} 확인 필요"


def _points(text, projects):
    topic, actions = _subject(text)
    need = requirement(text)
    level = None if need.skills else system_project_level(text, projects)
    if level == "performed":
        return 100, "해당 분야의 시스템·서비스 구현 프로젝트 수행"
    if level == "training":
        return 50, "관련 교육·업무 참여"
    if level == "unknown":
        return None, "해당 분야의 교육 또는 직접 수행 근거 필요"
    if not topic and not need.skills:
        return None, "역량명 확인 필요"
    best = (None, "수강 또는 직접 수행 근거 필요")
    for entry, actual in projects:
        if need.skills:
            direct = matches(need, actual, entry)
            partial = None if direct else _partial_knowledge(need, text, actual, entry)
            if not need.skills & actual.skills and not (direct or partial):
                continue
        elif not _has(entry, topic):
            continue
        if "인턴" in entry:
            points, reason = _internship(entry)
            if points is None:
                continue
            if points == 100 and (
                (need.skills and (need.actions or need.concepts or need.review or len(need.skills) > 1) and not direct)
                or (not need.skills and not all(verb in entry for verb in actions))
            ):
                points, reason = 50, "인턴 참여 · 요구 작업 일부 확인 필요"
            if points == 100:
                return points, reason
            if best[0] is None or points > best[0]:
                best = (points, reason)
            continue
        if re.search(r"희망|예정|계획|해보고 싶|실습을? 안", entry):
            continue
        if ABSENT.search(entry) and not TRAINING.search(entry):
            if best[0] is None:
                best = (0, "경험 없음 명시")
            continue
        training = TRAINING.search(entry)
        if training and re.search(r"경험.{0,3}없|직접.{0,12}(?:못했|하지\s*않)", entry):
            best = (50, "관련 교육·업무 참여")
            continue
        if UNCERTAIN.search(entry):
            continue
        if training_only(entry):
            best = (50, "관련 교육·업무 참여")
            continue
        if re.search(r"참관|회의|보조|구경|강의만|참여만", entry):
            continue
        if need.skills:
            if re.search(r"(?:사용|활용)\s*가능", entry) and not actual.actions:
                best = (50, "도구 사용 가능 · 지식 인정")
                continue
            if direct:
                return 100, "직접 수행 경험 · " + ", ".join(sorted(need.skills & actual.skills or need.skills))
            if partial:
                best = (50, partial)
            elif ("rest" in need.concepts and "rest" not in actual.concepts
                  and "api" in actual.skills and "개발" in actual.actions and best[0] is None):
                best = (None, "API 개발 경험은 있지만 REST 방식인지 확인이 필요해요")
            continue
        if actions == ["활용"] and re.search(r"설계|구축|개발|쿼리|사용|활용|운영", entry):
            return 100, "도구를 활용한 실습·업무"
        if not all(verb in entry for verb in actions):
            continue
        if ACTION.search(entry) or "경험" in entry:
            return 100, "직접 수행 경험"
    if need.review and best[0] is None:
        return None, "선택 조건과 필수 조건의 범위 확인 필요"
    return best


def _declared_skills(values):
    held = set()
    for text in values:
        if not (UNCERTAIN.search(text) or TRAINING.search(text) or
                re.search(r"인턴|희망|공부|배우|미숙|불가|제외|하고 싶|지원|아님|못\s*함", text)):
            held.update(parse(text).skills)
    return held


def _knowledge(text, profile, projects, held):
    """복합 요건의 기초 지식만 인정한다. 운영·구축 실적을 자격증으로 대체하지 않는다."""
    need = requirement(text)
    overlap = sorted(need.skills & held)
    declared = (50, f"{', '.join(overlap)} 보유 기술 · 지식 인정") if overlap else (0, "")
    if need.review or re.search(r"실무|경력|운영|구축|배포|이관|마이그레이션|migration|장애|프로젝트|인턴", text):
        return declared
    # 공고와 동일한 기술명 정규화를 사용한다. SQL Server를 SQL로 채점하지 않는다.
    topics = set(need.skills)
    if "sql" in topics and "튜닝" in need.actions:
        topics.add("tuning")
    if re.search(r"데이터\s*베이스|(?<![a-z0-9])(?:dbms|rdbms)(?![a-z0-9])", text):
        topics.add("db")
    if re.search(r"설계|백업|복구|보안|성능|관리", text):
        topics.discard("db")
    if not topics:
        return declared
    partial = need.actions or need.concepts or len(topics) > 1 or re.search(r"경험|설계|개발|구현|고급|숙련|전문|능숙", text)
    best = declared
    for code in sorted(topics):
        score, name = profile.get("_cert_scores", {}).get(code, (0, ""))
        if score:
            score = min(score, 50) if partial else score
            if score > best[0]:
                best = score, f"{name} · {code} 지식 인정"
        if best[0] < 50 and any(
            TRAINING.search(p) and not UNCERTAIN.search(p)
            and code in actual.skills for p, actual in projects
        ):
            best = 50, f"{code} 관련 교육"
    return best


def _fit_checks(checks):
    units = {}
    for index, check in enumerate(checks):
        if check["kind"] != "required":
            continue
        check, _ = split_personal_condition(check)
        if check is None:
            continue
        text = _clean(check["evidence"])
        # 연수는 자격 판정에 남겨 두고, 같은 문장에 명시된 기술 작업은 별도로 평가한다.
        eligibility = re.sub(r"\d+\s*(?:년|개월)\s*(?:이상|이하|미만|초과|[↑↓])?", "", text)
        need = requirement(text)
        # 수료 자체는 지원 자격이다. 실무 경험과의 선택 조건은 기존 검토 절차에 남긴다.
        if not need.review and TRAINING_COMPLETION.search(text):
            continue
        if not (need.skills and (need.actions or "경험" in text)):
            eligibility = text
        if (text in ("", "신입", "경력", "신입 가능", "경력무관", "경력 무관")
                or ELIGIBILITY.search(eligibility) or FRAGMENT.fullmatch(text)):
            continue
        parts = split_evidence(check["evidence"].strip())
        for part in parts:
            unit = check if len(parts) == 1 else dict(check, name=part, evidence=part)
            # 분리한 요건이 다른 원문에도 있을 수 있다. 원본 checks와 그 인덱스는 유지한다.
            key = _clean(part)
            if key not in units or unit["result"] == "unmet":
                units[key] = (index, unit)
    yield from units.values()


class FitEvidence(NamedTuple):
    labels: set[str]
    held: set[str]
    projects: list[tuple[str, Requirement]]
    certificates: set[str]


def prepare_evidence(profile):
    """추천 한 번에 사용하는 지원자의 기술·교육·수행 근거를 해석한다."""
    labels = {_clean(v) for v in profile.get("skills", [])}
    held = _declared_skills(labels)
    projects = list(_tasks(profile.get("projects", [])))
    projects.extend(_clean(v) for v in profile.get("skills", [])
                    if TRAINING.search(v) or ABSENT.search(v) or "인턴" in v)
    # 수행 평가와 지식 보정이 동일한 교육 근거를 사용한다.
    projects = [(entry, parse(entry)) for entry in projects if not NO_TRAINING.search(entry)]
    certificates = {"".join(v.casefold().split()) for v in profile.get("certificates", [])}
    certificates.update(certificate_key(v) for v in profile.get("certificates", []))
    return FitEvidence(labels, held, projects, certificates)


def assess_fit(checks, profile):
    """필수 역량 한 항목당 최대 100점. 근거가 없는 역량도 0점으로 평균에 포함한다."""
    prepared = profile.get("_fit_evidence")
    if not isinstance(prepared, FitEvidence):
        prepared = prepare_evidence(profile)
    labels, held, projects, certificates = prepared
    items = []
    for index, check in _fit_checks(checks):
        text = _clean(check["evidence"])
        if check["result"] == "unmet":
            items.append(Competency(check["name"], 0, "미충족 확인", index, check["evidence"]))
            continue
        # 자격증명 안의 '처리', '보안', '회계'를 실무나 지식 점수로 대체하지 않는다.
        # 목표 계획에서는 자격증 취득 후의 이력으로 같은 AND/OR 조건을 다시 확인한다.
        if has_certificate_requirement(text):
            status, _ = compare_qualification(text, {"certificates": certificates})
            met = status == "met" or check["result"] == "met"
            reason = "자격 조건 충족 확인" if met else "해당 자격증 보유 확인 필요"
            items.append(Competency(check["name"], 100 if met else None, reason, index, check["evidence"]))
            continue
        points, reason = _points(text, projects)
        if points is None and check["result"] == "met" and "인턴" in text:
            points, reason = 50, "인턴 참여 확인 · 결과물 확인 필요"
        elif (points is None and check["result"] == "met"
              and re.search(r"경험|프로젝트", text)
              and (not requirement(text).skills or text not in labels)):
            points, reason = 100, "해당 요건 충족 확인"
        if points != 100 and (held or profile.get("_cert_scores") or projects):
            knowledge, evidence = _knowledge(text, profile, projects, held)
            if knowledge > (points or 0):
                points, reason = knowledge, evidence
        items.append(Competency(check["name"], points, reason, index, check["evidence"]))
    return JobFit(items)
