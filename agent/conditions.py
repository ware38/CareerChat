"""공고의 적용 전형과 자격 조건을 해석한다. 원문 요건 하나는 한 번만 판정한다."""
import re

from rag.profile import CERTIFICATE, TECH, skill_key
from rag.skill_match import GIT_TOOL, OTHER_PERSON, TOOLS, matches, normalize, requirement

# '4년제'와 '2027년 졸업'은 업무 수행 기간이 아니다.
DURATION = re.compile(r"(?<!\d)(?:\d{1,2}\s*년(?!제|도)|\d{1,3}\s*개\s*월)")

# '장애 대응', '장애인 접근성 개발', '보훈 시스템 개발'은 업무로 남긴다.
_PERSONAL = re.compile(
    r"국가유공자|(?:국가)?보훈(?:보상)?대상|취업(?:보호|지원)대상|고용촉진(?:지원|장려)금대상|"
    r"장애인(?=$|[·ㆍ,;/.()：:]|및|또는|등|은|이신|인경우|을?우대|에한|만지원|지원자|전형|"
    r"복지카드|등록|증명|가점|특별채용|여부|관련법(?:령|규)에)"
)
_AVAILABILITY = re.compile(
    r"거주자|근거리(?:통근|출퇴근)|(?:자차|자가용|차량)(?:소지|소유|보유|이동|출퇴근)|"
    r"(?:근무|입사|출근|통근|출퇴근|운전|출장)(?:이)?가능|즉시출근|장기근속자|병역특례"
)


def split_personal_condition(check):
    """분석 원문은 보존하고 학습에 쓸 요건과 본인이 확인할 문구를 구분한다."""
    def personal(text):
        compact = "".join(text.split())
        return _PERSONAL.search(compact) or (check["kind"] == "preferred" and _AVAILABILITY.search(compact))

    text = check["evidence"] or check["name"]
    if not personal(text):
        return check, ""
    text = " ".join(text.split())
    # 선택 조건을 쪼개면 한쪽이 필수 과제처럼 보일 수 있다.
    if re.search(r"또는|혹은|중\s*(?:하나|택)", text):
        return None, text
    work, notices = [], []
    compact = "".join(text.split())
    for part in re.split(r"(?:[,，;]|\s+및\s+)(?![^()]*\))", text):
        part = part.strip()
        if not part:
            continue
        # '남구, 수영구 거주자'와 '해외출장, 지방출장 가능자'는 끝말을 공유한다.
        place = "거주자" in compact and re.fullmatch(r"[가-힣]+[시군구동]", part)
        availability = re.fullmatch(r"(?:국내외?|해외|지방)출장|장기근무", "".join(part.split()))
        # '장애인, 관련 법령에 따라 우대'의 뒷부분도 같은 안내다.
        legal = re.match(r"(?:관계|관련)?법(?:령|률|규)?에(?:따|의)", "".join(part.split()))
        if personal(part) or place or availability or legal:
            notices.append(part)
        else:
            work.append(part)
    if not work or not notices:
        return None, text
    skill = ", ".join(work)
    return dict(check, name=skill, evidence=skill), ", ".join(notices)


def certificate_key(name):
    """SQLD (SQL 개발자)와 SQLD의 표기를 통일한다."""
    return "".join(name.partition("(")[0].casefold().split())


def certificate_requirement(text):
    """이름 하나의 보유 조건만 처리한다. 복합 문장의 일부를 자격증으로 대체하지 않는다."""
    title = "".join(text.casefold().strip().lstrip("·ㆍ•* -").rstrip(".").split())
    title = re.sub(r"(?:자격증|자격|보유자?|소지자?|필수|우대|\(필수\))+$", "", title)
    # 공고의 공식 병기명만 축약한다. 괄호 안에 붙은 다른 지원 조건은 보존한다.
    title = {"sqld(sql개발자)": "sqld", "sqlp(sql전문가)": "sqlp"}.get(title, title)
    return title if CERTIFICATE.fullmatch(title) else None


def unrestricted(text):
    """'경력 무관'은 제한이 없다. '학력 무관, 학사 우대'처럼 다른 조건도 있으면 보존한다."""
    text = re.sub(r"\s+", "", text)
    return bool(re.fullmatch(
        r"(?:학력[:：]?(?:학력)?무관|경력[:：]?(?:경력)?무관(?:\(신입(?:지원)?가능\))?)[.]?", text
    ))


def year_bounds(text):
    """전체가 일반 경력 조건인 문구만 인정한다. 'DB 운영 경험 3년'은 별도 확인한다."""
    text = re.sub(r"\s+", "", text).lstrip("*ㆍ•-").rstrip(".").removesuffix("필수")
    text = re.sub(r"^\(?필수\)?[:：]?", "", text).removesuffix("(필수)")
    text = re.sub(r"^(?:경력[:：])?(?:신입(?:·|/|또는|및))?(?:경력)?", "", text)
    span = re.fullmatch(r"(\d+)년?(?:이상)?[~～∼–-](\d+)년(?:이하)?", text)
    if not span:
        span = re.fullmatch(r"(\d+)년이상(?:및)?(\d+)년이하", text)
    if span:
        low, high = int(span[1]), int(span[2])
        return (low, high) if low <= high else None
    limit = re.fullmatch(r"(\d+)년(이상|이하|↑|↓)", text)
    if limit:
        years = int(limit[1])
        return (years, None) if limit[2] in ("이상", "↑") else (None, years)
    return None


def track_for(req):
    """두 전형을 함께 적은 연수 조건은 경력 지원자에게만 적용한다."""
    if req["applies_to"] == "공통" and year_bounds(req["evidence"]):
        if "신입" in req["evidence"] and "경력" in req["evidence"]:
            return "경력"
    return req["applies_to"]


def comparison_name(name, evidence):
    """기술명 하나로 축약된 복합 조건은 원문으로 확인한다."""
    name = name.strip()
    text = evidence.strip()
    if name in ("학력", "전공", "경력", "경력 조건", "기술 경험", "자격증"):
        return text
    if name and not any(c.isspace() for c in name) and name.casefold() in text.casefold():
        simple = rf"{re.escape(name)}(?:을|를)?\s*(?:사용|활용)?\s*(?:필수|우대)?[.]?"
        if not re.fullmatch(simple, text, re.IGNORECASE):
            return text
    return name


# 공고 문구에 명시된 접속사만 해석한다. 쉼표로 나열된 자격증은 선택/동시 보유가 불명확하다.
_CONNECTOR = re.compile(
    r"\(|\)|(?<![a-z0-9])(?:and|or)(?![a-z0-9])|그리고|또는|혹은|이거나|및|[&|]", re.I
)
_AND = {"and", "및", "그리고", "&"}
_TECH = re.compile(r"[a-z][a-z0-9.+#-]*(?: [a-z0-9.+#-]+)*", re.I)


def has_certificate_requirement(text):
    """'정보처리기사 또는 SQLD'와 'SQLD 수준의 SQL 지식'을 구별한다."""
    return "자격증" in text or any(certificate_requirement(part) for part in _CONNECTOR.split(text))


def _major_key(value):
    # '전기공학'과 '전기공학과'는 같지만 '수학'이 '수학과'의 부분 문자열이라는 이유로 인정하지 않는다.
    key = "".join(value.split()).casefold()
    return key[:-1] if key.endswith("공학과") else key


def _group(text):
    """괄호 밖의 연결어만 분리하고, 모호한 혼합 문장은 면담에 남긴다."""
    depth = start = 0
    parts, operators = [], set()
    for token in _CONNECTOR.finditer(text):
        if token[0] == "(":
            depth += 1
        elif token[0] == ")":
            depth -= 1
            if depth < 0:
                return None, []
        elif depth == 0:
            parts.append(text[start:token.start()].strip())
            operators.add("all" if token[0].casefold() in _AND else "any")
            start = token.end()
    parts.append(text[start:].strip())
    if depth or len(operators) > 1 or not all(parts):
        return None, []
    if not operators and text.startswith("(") and text.endswith(")"):
        return None, [text[1:-1].strip()]
    return next(iter(operators), None), parts


def _combine(items, operator):
    """정보 누락은 실패가 아니다. OR은 한 건 충족, AND는 한 건 미충족이면 확정된다."""
    results = [result for result, _ in items]
    if not items:
        return "unknown", ""
    decisive, other = ("met", "unmet") if operator == "any" else ("unmet", "met")
    if decisive in results:
        return decisive, ""
    if all(r == other for r in results):
        return other, ""
    joiner = " 또는 " if operator == "any" else " 및 "
    return "unknown", joiner.join(label for status, label in items if status == "unknown")


# 자격 판정과 적합도 계산이 동일한 수행 문장을 읽는다.
# "설계하고 구축"과 "개발하고 싶다"는 유지하고, "수강 후 Java로 개발"은 분리한다.
_PROJECT_BOUNDARY = re.compile(
    r"[;\n]|[.!?]\s+|(?:와|과)\s*별도로\s+|"
    r"(?<=수강|수료|이수|학습|공부)한?\s*후\b\s*,?|"
    r"(?<=강의|강좌|수업)(?:를|을|만)?\s*(?:듣고|들었고|들은\s*(?:뒤|후))\s*,?|"
    r"(?:했지만|하고|한 뒤|했고|했으며|하며|[,，])\s*[,，]?\s*(?=[a-z가-힣])"
    r"(?!싶|개발|구현|운영|구성|관리|배포|테스트|설계|구축|추출|가공|분석|복구|복원|성능|백업|이관|이를)",
    re.I,
)
# 'HTML, CSS, JavaScript로 개발'의 기술들은 동작을 공유한다.
# 'Python 강의 수강, Java로 개발'처럼 작업이 바뀌는 쉼표는 그대로 분리한다.
_TOOL_NAME = rf"(?:{TECH.pattern}|{TOOLS.pattern}|(?<![a-z0-9])(?:html5|css3)(?![a-z0-9]))"
_TOOL_COMMA = re.compile(rf"{_TOOL_NAME}[ \t]*([,，])[ \t]*(?={_TOOL_NAME})", re.I)
TRAINING = re.compile(r"강의|강좌|수강|교육|이수|수료|부트캠프|학습|공부|수업|업무\s*보조|참여|참관")
_COURSE_ENDINGS = ("· 강의 수강", "· 부트캠프 수료")
UNCERTAIN = re.compile(
    r"예정|계획|희망|목표|관심|준비\s*중|(?:하|해\s*보)(?:고\s*싶|려(?:고|는|\b))|"
    r"(?:할|해\s*볼)\s*(?:거야|거예요|겁니다|생각)|예제(?:를|만)?\s*(?:봤|보았|읽)|"
    r"못\s*했|않았|하지\s*않|모르겠|미수료|안\s*했|담당하지|없|팀원(?:만|이)|동료(?:만|가)|"
    r"다른 사람이|타인|미경험|미사용|미보유|못\s*해|안\s*(?:함|써|해)|하지\s*못"
)


def project_clauses(project):
    # 이력서의 과정명에 '직접 개발하고 ...'가 들어가도 하나의 수강 기록이다.
    if project.endswith(_COURSE_ENDINGS):
        return [project]
    if "," not in project and "，" not in project:
        return _PROJECT_BOUNDARY.split(project)
    keep = {m.start(1) for m in _TOOL_COMMA.finditer(project)}
    parts, start = [], 0
    for boundary in _PROJECT_BOUNDARY.finditer(project):
        if boundary.start() not in keep:
            parts.append(project[start:boundary.start()])
            start = boundary.end()
    return [*parts, project[start:]]


def training_only(part):
    # '직접 개발하는 강의를 수강'에서 직접은 수강생이 아닌 강의 내용을 수식한다.
    return (part.endswith(_COURSE_ENDINGS)
            or re.search(r"하는\s*(?:강의|강좌|수업)(?:를|을|만)?\s*(?:수강|들었|이수)", part) is not None
            or (TRAINING.search(part) is not None and not re.search(r"직접|본인|담당|결과물", part)))


# 기술 태그에서 빠질 수 있는 조건이 있으면 점수와 관계없이 원문을 확인하도록 한다.
_DB_TOPIC = r"(?:잠금(?:\s*메커니즘)?|(?:트랜잭션\s*)?격리수준|옵티마이저|아키텍처)"
_DB_KNOWLEDGE = re.compile(
    rf"(?:rdbms|db|mysql|postgresql|oracle|mariadb|mssql)(?:의)?\s*{_DB_TOPIC}"
    rf"(?:\s*(?:및|과|와|,|·)\s*{_DB_TOPIC})*\s*(?:에\s*대한\s*)?"
    r"(?:이해도?|지식)(?:를|을)?\s*(?:보유|갖추|있)?(?:하신|신|는)?\s*(?:분)?"
)
_STACK_TERM = r"기술(?:\s*\(기술\))?"
_GIT_TEAMWORK = re.compile(
    r"git(?:\s*\((github|gitlab)\)|(hub|lab))?(?:을|를)?\s*(?:활용한|이용한|기반)?\s*"
    r"협업\s*경험(?:자|이\s*(?:있는|있으신)\s*분)?"
)
_FRONTEND = r"(?:프론트\s*엔드|front[ -]?end)"
_FRONTEND_WORK = re.compile(
    rf"{_STACK_TERM}(?:\s*(?:[,·ㆍ]|및|와|과)\s*{_STACK_TERM})*(?:을|를)?\s*"
    rf"(?:활용한|이용한|기반의?)?\s*{_FRONTEND}\s*개발\s*(?:[·ㆍ/]|및|과)\s*운영\s*"
    r"경험(?:자|이\s*(?:있는|있으신)\s*분)?"
)
_WEB_STANDARDS = re.compile(
    r"웹\s*표준\s*\(\s*html\s*[,·ㆍ]\s*css\s*[,·ㆍ]\s*javascript(?:\s*es6\+?)?\s*\)"
    r"(?:에\s*대한)?\s*이해(?:도)?(?:를\s*(?:갖추신|보유하신)\s*분)?"
)
_SCREEN = re.compile(rf"화면|웹\s*(?:페이지|사이트)|{_FRONTEND}|(?<![a-z])ui(?![a-z])")
_REST_WORK = re.compile(
    rf"(?:{_STACK_TERM}(?:\s*(?:및|와|과)\s*{_STACK_TERM})*(?:을|를)?\s*(?:활용한|기반의?)?\s*"
    r"백엔드\s*서비스\s*(?:및|와|과)\s*)?"
    r"rest api\s*(?:설계|구현|개발|연동)(?:\s*및\s*(?:구현|개발|연동))?\s*경험(?:자|이\s*(?:있는|있으신)\s*분)?"
)

# 기술 태그가 없는 분야별 시스템 구축 요건에만 적용한다. 기간·복합 조건은 원문 확인 대상이다.
_SYSTEM_WORK = re.compile(
    r"(?P<domain>[가-힣]{2,}?)\s*(?:유사(?:한)?\s*)?(?P<object>시스템|서비스)\s*"
    r"(?:구축|구현|개발)\s*경험(?:자|\s*가능자|이\s*(?:있는|있으신)\s*분)?"
)


_PERFORMED = re.compile(
    r"(?:\s*프로젝트(?:를)?\s*(?:직접\s*)?(?:진행|수행|완료|완성))?"
    r"(?:을|를)?\s*(?:직접\s*)?(?:했|하였|해\s*봤)(?:어요?|습니다|다|음|는데요?)(?=$|[.,!\s])"
)


def system_project_level(text, projects):
    """분야별 시스템·서비스 요건에만 적용한다. 분야, 대상, 수행 근거가 같은 절에 있어야 한다."""
    target = _SYSTEM_WORK.fullmatch(" ".join(text.split()).strip(" ·ㆍ•*-."))
    if not target:
        return None
    topic = re.compile(
        rf"(?<![가-힣]){target['domain']}\s*(?:유사(?:한)?\s*)?{target['object']}(?:을|를)?\s*"
        r"(?P<action>(?:직접\s*)?(?:구축|구현|개발))?"
    )
    level = "unknown"
    for entry, _ in projects:
        if UNCERTAIN.search(entry) or re.search(r"보조|참관|팀원|동료|친구|타인|예시|가정|기획만|참여만|[?]", entry):
            continue
        found = topic.search(entry)
        if not found:
            continue
        # 이력서 표에서 강의명에 '구현'이 있어도 수행으로 올리지 않는다.
        if entry.endswith(_COURSE_ENDINGS):
            level = "training"
            continue
        if not found["action"]:
            continue
        if _PERFORMED.match(entry, found.end()) or entry.endswith("· 프로젝트 경험 · 결과물 보유"):
            return "performed"
        if training_only(entry) or "인턴" in entry:
            level = "training"
    return level


def _direct_work(need, projects):
    """같은 수행 문장에 기술과 작업이 모두 있고 본인이 한 일인 경우만 사용한다."""
    for entry, actual in projects:
        if (UNCERTAIN.search(entry) or OTHER_PERSON.search(entry) or training_only(entry)
                or re.search(r"보조|참관|참여만|예시|가정|[?]|않|(?:안|못)\s*해", entry)):
            continue
        if matches(need, actual, entry):
            yield entry, actual.actions


def technical_proof(evidence, projects):
    """원문 전체를 설명하는 한 작업만 인정한다. 서로 다른 프로젝트의 단서는 합치지 않는다."""
    need = requirement(evidence)
    if not need.skills and system_project_level(evidence, projects) == "performed":
        return "met", ""
    if need.review or DURATION.search(evidence):
        return None
    text = normalize(evidence).lstrip("·ㆍ•* -").rstrip(".")
    text = re.sub(r"\s*(?:필수|우대)$", "", text)
    git = _GIT_TEAMWORK.fullmatch(text)
    if git:
        platform = git[1] or ("git" + git[2] if git[2] else "git")
        for entry, actions in _direct_work(need, projects):
            if (actions.intersection({"리뷰", "협업"})
                    and (platform == "git" or any(m[0] == platform for m in GIT_TOOL.finditer(entry)))):
                return "met", ""
        return "unknown", "Git을 활용해 직접 협업하거나 팀원의 코드를 리뷰한 경험 확인"
    if re.search(_FRONTEND, text) and _FRONTEND_WORK.fullmatch(TECH.sub("기술", text)):
        # matches가 같은 작업의 기술 조합과 개발·운영 두 동작을 모두 검사한다.
        if any(re.search(_FRONTEND, entry) for entry, _ in _direct_work(need, projects)):
            return "met", ""
        return "unknown", "공고에 나온 기술로 프론트엔드를 직접 개발하고 운영한 경험 확인"
    if _WEB_STANDARDS.fullmatch(text):
        # 웹 표준 이해에 한해 화면 구현으로 지식을 인정한다. 별도 ES6+ 사용 요건은 제외한다.
        versions = re.findall(r"\b(?:html5|css3)\b", evidence.casefold())
        for entry, actions in _direct_work(need, projects):
            if (actions.intersection({"개발", "제작"}) and _SCREEN.search(entry)
                    and all(version in entry for version in versions)):
                return "met", ""
        return "unknown", "HTML, CSS, JavaScript를 함께 사용해 직접 화면을 구현한 경험 확인"
    if not need.concepts:
        return None
    if _DB_KNOWLEDGE.fullmatch(text):
        topics = "·".join(sorted(need.concepts)).replace("격리수준", "격리 수준")
        hint = f"DB에서 {topics} 원리를 직접 테스트하거나 분석한 경험"
    elif "rest" in need.concepts and _REST_WORK.fullmatch(TECH.sub("기술", text)):
        hint = ("공고의 기술로 백엔드 서비스와 REST API를 함께 개발했는지" if "백엔드" in text
                else "REST API를 사용해 공고에 명시된 작업을 직접 수행했는지")
    else:
        return None
    for entry, actual in projects:
        if (UNCERTAIN.search(entry) or training_only(entry)
                or re.search(r"참관|보조|팀원|동료|친구|않|타인|계획|예시|하고\s*싶|[?]|하지\s*못|(?:안|못)\s*해", entry)):
            continue
        if not matches(need, actual, entry):
            continue
        if "rest" not in need.concepts and not actual.actions.intersection({"테스트", "분석"}):
            continue
        if "백엔드" in text and not re.search(r"백엔드|서버|back[ -]?end", entry):
            continue
        return "met", ""
    return "unknown", hint


def _project_result(skill, action, projects):
    """보유 기술 목록 대신 같은 수행 문장에서 기술과 작업을 확인한다."""
    token = re.compile(r"(?<![a-z0-9])" + re.escape(skill) + r"(?![a-z0-9+#])", re.I)
    for project in projects:
        for part in project_clauses(project):
            if (not token.search(part) or UNCERTAIN.search(part) or training_only(part)
                    or re.search(r"참관|보조|팀원|않", part)):
                continue
            # '개발 입문 부트캠프'의 과정명은 수행 근거에서 제외한다.
            part = re.sub(r"(?:개발|구현|설계|운영|프로젝트)\s*(?:입문\s*)?(?:부트캠프|교육|과정)", "", part)
            if action in part or (action == "개발" and "구현" in part):
                return "met", ""
    return "unknown", f"{skill}로 {action}한 프로젝트나 업무 경험"


def _expression(text, profile, field="skills", action=None):
    op, parts = _group(text)
    if not parts:
        return "unknown", f"조건의 선택 또는 동시 적용 여부: {text}"
    if op:
        return _combine([_expression(part, profile, field, action) for part in parts], op)
    if parts[0] != text:
        return _expression(parts[0], profile, field, action)
    cert = certificate_requirement(text)
    if field == "certificates" or cert:
        title = re.sub(r"\s*(?:자격증|자격|보유자?|소지자?)+$", "", text)
        key = cert or "".join(title.split()).casefold()
        if key and any(certificate_key(c) == key for c in profile.get("certificates", [])):
            return "met", ""
        return "unknown", f"{title} 자격증 보유 여부"
    if field == "major":
        actual = profile.get("major")
        if isinstance(actual, str) and actual.strip() and _major_key(actual) == _major_key(text):
            return "met", ""
        return "unknown", f"{text} 전공 여부"
    if not _TECH.fullmatch(skill_key(text)):
        return "unknown", text
    if action:
        return _project_result(text, action, profile.get("projects", []))
    if any(skill_key(v) == skill_key(text) for v in profile.get("skills", [])):
        return "met", ""
    return "unknown", f"{text} 사용 가능 여부"


def compare_qualification(evidence, profile, *, check_years=None):
    """지원 자격의 명확한 표현만 판정한다. 원문과 판정 항목 수는 그대로 유지한다."""
    text = " ".join(evidence.split()).lstrip("·ㆍ•* -").rstrip(".")
    text = re.sub(r"\s*(?:필수|우대)$", "", text).strip()
    bounds = year_bounds(text)
    if bounds:
        if check_years is None:
            return "unknown", "지원 전형과 실제 경력 연수"
        return check_years(bounds)
    if DURATION.search(text):
        op, parts = _group(text)
        # '경력 3년 이상 및 Java'만 분리한다. 'Java 또는 Python 경력 3년'은
        # 뒤의 연수가 어디까지 적용되는지 불분명하므로 기술 하나로 판정하지 않는다.
        if op and any(year_bounds(part) for part in parts):
            return _combine([compare_qualification(part, profile, check_years=check_years)
                             for part in parts], op)
        return "unknown", f"총경력과 구분해 해당 업무의 실제 기간 확인: {text}"
    # 괄호를 제거하기 전 공식 자격명과 괄호 안의 별도 조건을 구별한다.
    if certificate_requirement(text):
        return _expression(text, profile, "certificates")
    if "전공" in text and "자격증" in text:
        op, parts = _group(text)
        if op:
            items = [compare_qualification(part, profile, check_years=check_years) for part in parts]
            return _combine(items, op)
        return "unknown", f"전공과 자격증의 적용 범위 확인: {text}"
    major = re.fullmatch(r"(?:전공|전공학과)\s*[:：]\s*(.+)", text)
    if major:
        choices = [s.strip() for s in major[1].split(",") if s.strip()]
        if choices:
            return _combine([_expression(s, profile, "major") for s in choices], "any")
    if re.search(r"자격증|자격\s*[:：]|소지자", text):
        # '기사 및 업무 관련 자격증'은 첫 자격증만으로 전체를 충족시킬 수 없다.
        titles = re.sub(r"^자격증?\s*[:：]\s*", "", text)
        titles = re.sub(r"\s*(?:자격증\s*)?(?:소지|보유)자?$", "", titles)
        if "," in titles and "또는" not in titles and "등" not in titles:
            return "unknown", f"{titles} 중 필요한 자격증의 범위와 보유 여부"
        examples = re.search(r"\(([^()]+)\s*등\)", titles)
        if examples:
            titles = examples[1]
        titles = re.sub(r"\s+등\s+(?:[^,]*자격증|(?:IT\s+|SW\s*개발\s+)?관련)$", "", titles, flags=re.I)
        options = re.split(r"[,·ㆍ]", titles) if examples or " 등 " in text else [titles]
        return _combine([_expression(t.strip(), profile, "certificates") for t in options], "any")
    if "전공" in text:
        listed = re.fullmatch(r"(.+?)\s*전공자?", text)
        if listed and "관련" not in text:
            return _expression(listed[1].strip(), profile, "major")
        return "unknown", f"전공 또는 공고의 대체 조건 확인: {text}"
    if re.search(r"경험|프로젝트|실무", text):
        work = re.fullmatch(
            r"(.+?)(?:을|를)?\s*(?:활용한|이용한|기반의?)?\s*"
            r"(개발|구현|설계|운영|프로젝트)\s*경험(?:자|이 있는 분)?", text
        )
        if work:
            return _expression(work[1].strip(), profile, action=work[2])
        return "unknown", f"본인이 직접 수행한 업무나 결과물 확인: {text}"
    text = re.sub(r"(?:을|를)?\s*(?:등\s+데이터\s+활용\s+가능자|사용|활용|가능자?|보유)$", "", text)
    options = re.fullmatch(r"(.+?)\s*중\s*(?:하나|택\s*1|1개|1가지)(?:\s*이상)?", text)
    if options:
        choices = re.split(r"[,/·ㆍ]", options[1])
        return _combine([_expression(option.strip(), profile) for option in choices], "any")
    return _expression(text.strip(), profile)
