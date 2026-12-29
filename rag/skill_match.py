"""공고와 이력에 공통으로 쓰는 로컬 역량 해석 규칙. 원문과 자격 판정은 유지한다."""
import re
from dataclasses import dataclass
from functools import lru_cache

from rag.competencies import codes

ENGINES = {"mysql", "postgresql", "mariadb", "oracle"}
# 제품명과 일반 DB, 작업 태그를 중복 집계하지 않는다.
NORMALIZE = (
    (r"자바\s*스크립트", "javascript"),
    (r"스프링\s*부트|(?<![a-z])springboot(?![a-z])", "spring boot"),
    (r"(?<![a-z])(?:dbms|database)(?![a-z])", "db"),
    (r"데이터\s*베이스", "db"),
    (r"(?<![a-z])(?:migration|migrate)(?![a-z])|마이그레이션", "이관"),
    (r"백\s*업|(?<![a-z])backup(?![a-z])", "백업"),
    (r"복원|(?<![a-z])restore(?![a-z])", "복구"),
    (r"최적화|튜닝|성능\s*개선", "튜닝"),
    (r"버전[을를]?\s*관리", "관리"),
)
WORK = re.compile(r"설계|구축|구성|개발|구현|작성|추출|가공|정리|분석|시각화|배포|운영|관리|제작|"
                  r"연동|처리|모니터링|튜닝|이관|백업|복구|보안|자동화|수집|테스트")
USAGE = re.compile(r"사용|활용|이용|적용|실습|수행|경험|쿼리|다뤄|다루|해봤")
CHOICE = re.compile(r"또는|혹은|중\s*(?:하나|[1한])|택\s*1|\bor\b", re.I)


@dataclass(frozen=True)
class Requirement:
    skills: frozenset[str]
    actions: frozenset[str]
    operator: str
    level: str
    review: bool


@lru_cache(maxsize=4096)
def requirement(text):
    """공고만 캐시한다. 사용자 이력은 세션 밖에 남기지 않는다."""
    return parse(text)


def parse(text):
    text = " ".join(text.casefold().split())
    for pattern, replacement in NORMALIZE:
        text = re.sub(pattern, replacement, text)
    skills = set(codes(text)) - {"db_design", "db_build"}
    if skills & ENGINES:
        skills.discard("db")
    if skills & {"aws", "azure", "gcp"}:
        skills.discard("cloud")
    # 분석/수집은 구체적인 도구와 함께 나오면 그 도구로 하는 작업이다.
    if re.search(r"(?<![a-z0-9])sql(?![a-z0-9])", text):
        skills.add("sql")
        skills.discard("tuning")
    if skills & {"sql", "python", "excel", "tableau"}:
        skills -= {"analysis", "visualization", "data_collection", "data_preprocessing"}
    actions = set(WORK.findall(text))
    if "개발" in actions or "구현" in actions:
        actions -= {"구현"}
        actions.add("개발")
    # 기술 선택지의 슬래시만 OR로 해석한다. CI/CD, 개발/운영 등은 그대로 둔다.
    if "/" in text:
        text = re.sub(r"(\S+)\s*/\s*(\S+)",
                      lambda m: f"{m[1]} 또는 {m[2]}" if codes(m[1]) and codes(m[2]) else m[0], text)
    choice = len(skills) > 1 and CHOICE.search(text)
    review = bool(choice and (re.search(r"및|그리고|(?:와|과)\s", text) or
                              any(WORK.search(part) for part in CHOICE.split(text)[:-1])))
    level = "practice" if actions or re.search(r"실무|프로젝트|경험|인턴", text) else (
        "use" if USAGE.search(text) else "knowledge")
    return Requirement(frozenset(skills), frozenset(actions), "OR" if choice else "AND", level, review)


def matches(need, actual, entry):
    """한 작업 절의 기술과 수행 내용을 함께 검사한다."""
    if not need.skills or need.review:
        return False
    held = set(actual.skills)
    if held & ENGINES:
        held.add("db")
    if need.operator == "OR":
        if not need.skills & held:
            return False
    elif not need.skills <= held:
        return False
    if not need.actions <= actual.actions:
        return False
    return bool(actual.actions or USAGE.search(entry))
