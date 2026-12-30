"""공고와 이력에 공통으로 쓰는 로컬 역량 해석 규칙. 원문과 자격 판정은 유지한다."""
import re
from dataclasses import dataclass
from functools import lru_cache

from rag.competencies import codes

ENGINES = {"mysql", "postgresql", "mariadb", "oracle", "mssql"}
CLOUDS = {"aws", "azure", "gcp"}
# 슬래시가 같은 종류의 도구 사이에 있을 때에만 선택 조건으로 추정한다.
ALTERNATIVES = (ENGINES, CLOUDS, {"java", "kotlin", "python", "javascript", "typescript", "c", "cpp", "csharp", "swift"},
                {"react", "vue", "next_js"}, {"linux", "windows"})
# 제품명과 일반 DB, 작업 태그를 중복 집계하지 않는다.
NORMALIZE = (
    # 자격증 취득과 실무 수행은 따로 채점한다.
    (r"정보\s*처리\s*(?:산업\s*)?(?:기사|기능사)|빅데이터\s*분석\s*기사|"
     r"sql[dp]\s*\(\s*sql\s*(?:개발자|전문가)\s*\)", "자격증"),
    (r"자바\s*스크립트|(?<![a-z0-9])java\s*sc\s*ript(?![a-z0-9])", "javascript"),
    (r"(?<![a-z0-9])(?:ms\s*sql|sql[ -]?server)(?![a-z0-9])", "mssql"),
    (r"(?<![a-z0-9])(my|no|postgre)\s+sql(?![a-z0-9])", r"\1sql"),
    (r"(?<![a-z0-9])maria\s+db(?![a-z0-9])", "mariadb"),
    (r"(?<![a-z0-9])rest(?:ful)?[\s-]*apis?(?![a-z0-9])", "rest api"),
    (r"(?<![a-z0-9])nodejs(?![a-z0-9])", "node.js"),
    (r"(?<![a-z0-9])html5(?![a-z0-9])", "html"),
    (r"(?<![a-z0-9])css3(?![a-z0-9])", "css"),
    (r"데이터\s*(분석|모델링|전처리|시각화|수집|마트|아키텍처|파이프라인)", r"데이터 \1"),
    (r"(?<![a-z0-9])db\s*손해보험", "손해보험"),
    (r"스프링\s*부트|(?<![a-z])springboot(?![a-z])", "spring boot"),
    (r"(?<![a-z])(?:dbms|rdb|database)(?![a-z])", "db"),
    (r"데이터\s*베이스", "db"),
    (r"아키텍쳐|(?<![a-z])architecture(?![a-z])", "아키텍처"),
    (r"(?<![a-z])kernel(?![a-z])", "커널"),
    (r"(?<![a-z])optimizer(?![a-z])", "옵티마이저"),
    (r"(?<![a-z0-9])lock(?:s|ing)?(?![a-z0-9])|(?<![가-힣])락(?=(?:과|을|이|의|은)?(?![가-힣]))", "잠금"),
    (r"격리\s*(?:수준|레벨)|(?<![a-z0-9])isolation[ _-]*levels?(?![a-z0-9])", "격리수준"),
    (r"(?<![a-z])browser(?![a-z])", "브라우저"),
    (r"(?<![a-z])(?:migration|migrate)(?![a-z])|마이그레이션", "이관"),
    (r"백\s*업|(?<![a-z])backup(?![a-z])", "백업"),
    (r"복원|(?<![a-z])restore(?![a-z])", "복구"),
    (r"최적화|튜닝|성능\s*개선", "튜닝"),
    (r"버전[을를]?\s*관리", "관리"),
)
# 통계용 태그와 별도로 공고와 이력 비교에 쓰는 기술명이다.
TOOLS = re.compile(
    r"(?<![a-z0-9])(?:mssql|windows|ios|android|swift|unity|pytorch|spark|airflow|"
    r"next\.js|three\.js|webgl|html|css|websocket|graphql|pandas|waf|ips|splunk)(?![a-z0-9])")
WORK = re.compile(r"설계|구축|구성|개발|구현|작성|추출|가공|정리|분석|시각화|배포|운영|관리|제작|"
                  r"연동|처리|모니터링|튜닝|이관|백업|복구|보안|자동화|수집|테스트")
# 도구 사용만으로 세부 원리의 이해까지 인정하지 않는다.
CONCEPT = re.compile(r"커널|아키텍처|옵티마이저|잠금|격리수준|브라우저|(?<![a-z0-9])rest(?= api)|(?<![a-z0-9])http(?![a-z0-9]|://)")
ACTION_CHOICE = re.compile(r"(?:" + WORK.pattern + r")\s*(?:또는|혹은)\s*(?:" + WORK.pattern + r")")
USAGE = re.compile(r"사용|활용|이용|적용|실습|수행|경험|쿼리|다뤄|다루|해봤")
# '팀원 4명과', '팀원들과'는 동반 표현이다. '팀원이', '팀원들이' 등은 본인 근거로 쓰지 않는다.
OTHER_PERSON = re.compile(r"(?:팀원|동료)(?!들?(?:\s*\d+\s*명)?(?:과|와)(?:\s|$))|타인|친구|다른\s*사람")
GIT_TOOL = re.compile(r"(?<![a-z0-9])git(?:hub|lab)?(?![a-z0-9])")
GIT_COLLABORATION = re.compile(
    r"협업(?:을|도)?\s*(?:직접\s*)?(?:(?:수행|진행)(?:을)?\s*)?"
    r"(?:했|하였|해\s*봤)(?:어요?|습니다|다|음|고|으며)[.!]?$")
# '코드를 리뷰했고, ...'는 project_clauses에서 '코드를 리뷰'로 끊긴다.
PULL_REVIEW = re.compile(
    r"(?:(?<![a-z0-9])(?:pr|mr|(?:pull|merge)[ -]?request)(?![a-z0-9])|(?:풀|머지)\s*리퀘스트)"
    r"(?:로|에서|의|을|를)?\s*(?:코드를\s*리뷰|(?:코드(?:를)?\s*)?리뷰(?:를)?\s*(?:진행|수행)?"
    r"(?:했|하였)(?:어요?|습니다|다|음|고|으며))[.!]?$")
TOGETHER = re.compile(r"\s*(?:및|그리고|(?:와|과)\s+|\s+and\s+)\s*")
CHOICE = re.compile(r"또는|혹은|중\s*(?:하나|[1한])|택\s*1|\bor\b", re.I)


@dataclass(frozen=True)
class Requirement:
    skills: frozenset[str]
    actions: frozenset[str]
    operator: str
    level: str
    review: bool
    concepts: frozenset[str]
    action_operator: str


@lru_cache(maxsize=4096)
def requirement(text):
    """공고만 캐시한다. 사용자 이력은 세션 밖에 남기지 않는다."""
    return parse(text)


def _skills(text):
    skills = set(codes(text)) - {"db_design", "db_build"}
    skills.update(m[0].replace(".", "_") for m in TOOLS.finditer(text))
    # 단독 RDS는 원격 데스크톱 등 다른 의미도 있다. AWS 제품임이 명확할 때만 인정한다.
    if re.search(r"(?<![a-z0-9])(?:aws|amazon)\s+rds(?![a-z0-9])", text):
        skills.update(("aws", "rds"))
    if re.search(r"통계\s*(?:모형|모델)|\bstatistical\s+model", text):
        skills.add("statistical_model")
    if re.search(r"데이터\s*웨어하우스", text):
        skills.add("data_warehouse")
    if "데이터 파이프라인" in text:
        skills.add("data_pipeline")
    if re.search(r"(?<![a-z0-9-])c(?![a-z0-9+#])\s*(?:언어|/\s*c\+\+|(?:또는|혹은)\s*c\+\+|개발|활용|사용|프로그래밍)", text) or text == "c":
        skills.add("c")
    if skills & ENGINES and not re.search(r"(?:(?:또는|혹은)\s*db|(?<![a-z])db\s*(?:또는|혹은))", text):
        skills.discard("db")
    if skills & CLOUDS:
        skills.discard("cloud")
    # 분석/수집은 구체적인 도구와 함께 나오면 그 도구로 하는 작업이다.
    if re.search(r"(?<![a-z0-9])sql(?![a-z0-9])", text):
        skills.add("sql")
        skills.discard("tuning")
    if skills & {"sql", "python", "excel", "tableau"}:
        skills -= {"analysis", "visualization", "data_collection", "data_preprocessing"}
    return skills


def _relation(text, skills):
    """여러 기술과 작업의 관계를 AND/OR 한 묶음으로 나타낼 수 없으면 검수한다."""
    if len(skills) < 2:
        return "AND", False
    if "/" in text:
        # 개발/운영 등 작업 사이의 슬래시는 선택 조건으로 바꾸지 않는다.
        def separate(match):
            if _skills(match[1]) and _skills(match[2]):
                return match[1] + " 또는 "
            return match[0]

        expanded = re.sub(r"([^\s/]+)\s*/\s*(?=([^\s/]+))", separate, text)
        if expanded != text and not any(skills <= group for group in ALTERNATIVES):
            # Java/Spring은 둘 다 요구하며 다른 대안까지 섞인 경우 검수한다.
            return "AND", bool(CHOICE.search(text))
        text = expanded
    if not CHOICE.search(text):
        return "AND", False
    # 'Java 및 Python 또는 Kotlin'은 보류. 'MySQL 또는 PostgreSQL 운영 및 관리'는 단순 선택.
    mixed = sum(bool(_skills(part)) for part in TOGETHER.split(text)) > 1
    separate_actions = any(WORK.search(part) for part in CHOICE.split(text)[:-1])
    branches = re.split(r"또는|혹은|\bor\b", text)
    compound = len(branches) > 1 and any(len(_skills(part) & skills) > 1 for part in branches)
    return "OR", mixed or separate_actions or compound


def normalize(text):
    text = " ".join(text.casefold().split())
    for pattern, replacement in NORMALIZE:
        text = re.sub(pattern, replacement, text)
    return text


def parse(text):
    text = normalize(text)
    skills = _skills(text)
    actions = set(WORK.findall(text))
    # GitHub 주소나 Actions 자동화만으로는 Git 협업을 인정하지 않는다.
    if (GIT_TOOL.search(text) and not OTHER_PERSON.search(text)
            and not re.search(r"https?://|예시|가정|예를\s*들", text)):
        if PULL_REVIEW.search(text):
            skills.update(("git", "collaboration"))
            actions.add("리뷰")
        elif GIT_COLLABORATION.search(text):
            skills.update(("git", "collaboration"))
            actions.add("협업")
    if "개발" in actions or "구현" in actions:
        actions -= {"구현"}
        actions.add("개발")
    operator, review = _relation(text, skills)
    concepts = frozenset(CONCEPT.findall(text))
    action_operator = "AND"
    if ACTION_CHOICE.search(text):
        # 도구 선택과 작업 선택을 구분한다. 여러 조건이 얽히면 원문 확인 대상으로 둔다.
        if len(actions) == 2 and len(skills) == 1 and len(CHOICE.findall(text)) == 1:
            action_operator = "OR"
        else:
            review = True
    elif len(skills) == 1 and re.search(r"또는|혹은", text):
        # 선택지의 한쪽만 인식한 경우 그 기술 하나로 전체 조건을 확정하지 않는다.
        review = not re.search(r"(?:또는|혹은)\s*(?:이|그)에\s*준하는", text)
    level = "practice" if actions or re.search(r"실무|프로젝트|경험|인턴", text) else (
        "use" if USAGE.search(text) else "knowledge")
    return Requirement(frozenset(skills), frozenset(actions), operator, level, review, concepts, action_operator)


def matches_context(need, actual):
    """같은 절에서 기술 조합과 세부 개념을 모두 입증했는지 확인한다."""
    if not need.skills or need.review or actual.review or "OR" in (actual.operator, actual.action_operator):
        return False
    held = set(actual.skills)
    if held & ENGINES or "rds" in held:
        held.add("db")
    if need.operator == "OR":
        if not need.skills & held:
            return False
    elif not need.skills <= held:
        return False
    return need.concepts <= actual.concepts


def matches(need, actual, entry):
    """한 작업 절의 기술과 수행 내용을 함께 검사한다."""
    if not matches_context(need, actual):
        return False
    if need.action_operator == "OR":
        return bool(need.actions & actual.actions)
    if not need.actions <= actual.actions:
        return False
    return bool(actual.actions or USAGE.search(entry))
