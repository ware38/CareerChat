"""IT 외 직무의 수집·추천·통계에서 공유하는 직무명 기준."""
import re


BUSINESS = {
    "마케팅": r"마케팅|마케터|marketing|marketer",
    "영업": r"영업(?!소|시간|일)|세일즈|(?<![a-z])sales(?![a-z])",
    "회계": r"회계|경리|세무|accounting",
    "재무": r"재무|자금관리|finance",
    "인사": r"인사(?!시스템|말)|채용담당|리크루터|recruiter|(?<![a-z])HR(?:M|D|BP)?(?![a-z])",
    "경영지원": r"경영\s*지원|총무|일반행정|사무행정",
    "경영기획": r"경영\s*기획|전략\s*기획|사업\s*기획",
    "물류": r"물류|(?<![a-z])SCM(?![a-z])|logistics|공급망",
    "구매": r"구매|자재관리|procurement",
    "무역": r"무역|수출입|통관",
    "품질관리": r"품질\s*(?:보증|관리|검사)|(?<![a-z])QC(?![a-z])",
    "생산관리": r"생산\s*관리|생산\s*기획",
    "디자인": r"디자인|디자이너|designer",
}


def business_role(title):
    # 업무 도메인이 직무로 잘못 분류되는 것을 방지한다. 예: 물류 시스템 백엔드 개발자.
    if re.search(r"백엔드|프론트엔드|풀스택|개발자|프로그래머|데이터\s*엔지니어|"
                 r"(?:back|front)[ -]?end|software engineer|developer|"
                 r"(?:회계|물류|인사|영업|재무)\s*(?:시스템|솔루션|프로그램)\s*(?:개발|구축)", title, re.I):
        return None
    return next((key for key, pattern in BUSINESS.items() if re.search(pattern, title, re.I)), None)


SPECIALTIES = {
    "해외영업": r"해외\s*영업|(?:global|overseas|international)\s+sales\b",
    "보안 엔지니어": r"보안\s*엔지니어|security\s+engineer\b",
    "클라우드 엔지니어": r"클라우드\s*엔지니어|cloud\s+engineer\b",
}


def role_match(query, title, normalize):
    if query in SPECIALTIES:
        if re.search(SPECIALTIES[query], title, re.I):
            return True
        if query == "보안 엔지니어":
            return bool(re.search(r"보안.*엔지니어", title) and not re.search("영업|경비", title))
        return False
    if query in BUSINESS:
        return business_role(title) == query
    return normalize(query) in normalize(title)


DB_ROLE = re.compile(
    r"(?<![a-z])(?:dba(?![a-z])|(?:db|데이터베이스|database)[ -]*(?:엔지니어|관리자|engineer|administrator))", re.I)


ROLE_PATTERNS = {
    "data_engineering": r"데이터\s*엔지니어|data\s*engineer|빅데이터\s*개발",
    "data_science": r"데이터\s*사이언|data\s*scientist",
    "data_analysis": r"데이터\s*분석|data\s*analyst",
    "fullstack": r"풀\s*스택|full[ -]?stack",
    "backend": r"백[엔앤]드|back[ -]?end|서버\s*개발",
    "frontend": r"프[론런]트엔드|front[ -]?end",
    "security": SPECIALTIES["보안 엔지니어"] + r"|정보\s*보안|보안\s*(?:시스템|솔루션|운영)|모의해킹",
    "devops": r"\bdevops\b|데브옵스",
    "network": r"네트워크\s*(?:관제|엔지니어|운영)|^네트워크$|network\s*engineer",
    "systems": r"시스템\s*엔지니어|systems?\s*engineer",
    "qa": r"\bqa\b|테스터|품질\s*테스트|테스트\s*자동화",
    "embedded": r"펌웨어|임베디드|embedded|firmware",
    "machine_learning": r"머신러닝|딥러닝|machine\s*learning|(?:ai|ml)\s*(?:엔지니어|engineer|개발)",
    "cloud": SPECIALTIES["클라우드 엔지니어"],
    "mobile": r"모바일\s*개발|android|안드로이드|(?<![a-z])ios(?![a-z])",
    "web": r"웹\s*개발|web\s*developer",
    "software": r"개발자|프로그래머|software\s*engineer|(?:소프트웨어|솔루션|java|s/?w)\s*개발",
}


def role_category(title):
    """원 직무명은 보존하고 확실히 구분되는 것만 분류한다."""
    title = title or ""
    if DB_ROLE.search(title):
        return "database_admin"
    for category, pattern in ROLE_PATTERNS.items():
        if re.search(pattern, title, re.I):
            return category
    return business_role(title) or "unclassified"
