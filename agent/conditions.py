"""추출과 분석에서 함께 쓰는 공고의 단순 경력·무관 표기 해석."""
import re

from rag.profile import CERTIFICATE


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
    return bool(re.fullmatch(r"(?:학력[:：]?(?:학력)?|경력[:：]?(?:경력)?)무관[.]?", text))


def year_bounds(text):
    """전체가 일반 경력 조건인 문구만 인정한다. 'DB 운영 경험 3년'은 별도 확인한다."""
    text = re.sub(r"\s+", "", text).lstrip("*ㆍ•-").rstrip(".").removesuffix("필수")
    text = re.sub(r"^(?:경력[:：])?(?:신입(?:·|/|또는))?(?:경력)?", "", text)
    span = re.fullmatch(r"(\d+)년?(?:이상)?[~～∼–-](\d+)년(?:이하)?", text)
    if span:
        return int(span[1]), int(span[2])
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
