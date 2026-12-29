"""수집·추천·통계에서 공유하는 직무명과 직무군 기준."""
import re

from rag.chat.intent import role_key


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
    r"(?<![a-z0-9])(?:dba(?![a-z0-9])|(?:db|데이터\s*베이스|database)[ -]*(?:엔지니어|관리자|engineer|administrator)(?![a-z]))", re.I)


ROLE_PATTERNS = {
    "data_engineering": r"데이터\s*(?:엔지니어|플랫폼\s*개발)|data\s*engineer|빅데이터\s*개발",
    "data_science": r"데이터\s*사이언|data\s*scientist",
    "data_analysis": r"데이터\s*분석|data\s*analyst",
    "fullstack": r"풀\s*스택|full[ -]?stack",
    "backend": r"백[엔앤]드|back[ -]?end|서버\s*개발",
    "frontend": r"프[론런]트\s*(?:엔드|엔지니어)|front[ -]?end|웹\s*퍼블리",
    "security": SPECIALTIES["보안 엔지니어"] + (
        r"|정보\s*(?:보안|보호)|보안\s*(?:시스템|솔루션|운영|컨설팅)|모의해킹|취약점\s*(?:분석|진단)"),
    "mlops": r"(?<![a-z])mlops(?![a-z])",
    "devops": r"\bdevops\b|데브옵스",
    "network": r"네트워크\s*(?:상주\s*)?(?:관제|엔지니어|운영|관리자)|^네트워크$|network\s*engineer",
    "systems": r"시스템\s*엔지니어|systems?\s*engineer|서버\s*(?:op\b|인프라.*운영)",
    "qa": r"(?<![a-z])qa(?![a-z])|테스터|품질\s*테스트|테스트\s*자동화|sw\s*품질",
    "embedded": r"펌웨어|임베디드|embedded|firmware",
    "machine_learning": r"머신러닝|딥러닝|컴퓨터\s*비전|machine\s*learning|(?<![a-z])(?:ai|ml|llm)\s*(?:엔지니어|engineer|개발|연구)",
    "cloud": SPECIALTIES["클라우드 엔지니어"] + r"|클라우드\s*(?:sa\b|아키텍트|플랫폼\s*개발)",
    "mobile": r"모바일\s*개발|android|안드로이드|(?<![a-z])ios(?![a-z])",
    "web": r"(?:웹|web)\s*(?:개발|프로그래머|developer)",
    "hardware": r"(?:하드웨어|(?<![a-z])h/?w)\s*(?:설계|개발|엔지니어)|회로\s*설계",
    "mechanical_design": r"(?:기계|기구물?)\s*설계",
    "software": r"개발자|프로그래머|software\s*engineer|(?:소프트웨어|(?<![a-z])s/?w)\s*(?:개발|엔지니어|설계)"
                r"|(?:솔루션|java|클라이언트|서비스|시스템)\s*(?:운영\s*[/및]\s*)?개발",
    "it_support": r"전산\s*(?:장비\s*)?(?:유지보수|관리|운영|팀)|it\s*서비스\s*지원|솔루션\s*엔지니어",
    "product_planning": r"(?:플랫폼|서비스|제품)\s*기획",
}


SUPPORT_ROLES = {
    "사무지원": r"사무\s*(?:보조|직)|일반\s*사무|연구\s*행정|(?:임원\s*)?비서$",
    "고객지원": r"고객\s*(?:상담|지원)|전화\s*상담",
    "시설관리": r"시설물?\s*관리|시설팀",
    "시설보안": r"경비\s*(?:보안|원|직)|건물\s*보안원|시설\s*보안|보안사원",
    "물류": r"지게차\s*운전|창고\s*관리",
}


ROLE_LABELS = {
    **{name: name for name in (*BUSINESS, *SUPPORT_ROLES)},
    "database_admin": "DBA", "data_engineering": "데이터 엔지니어",
    "data_science": "데이터 사이언스", "data_analysis": "데이터 분석",
    "fullstack": "풀스택", "backend": "백엔드", "frontend": "프론트엔드",
    "security": "정보보안", "mlops": "MLOps", "devops": "DevOps",
    "network": "네트워크", "systems": "시스템 엔지니어", "qa": "QA",
    "embedded": "임베디드", "machine_learning": "AI·ML", "cloud": "클라우드",
    "mobile": "모바일", "web": "웹 개발", "hardware": "하드웨어",
    "mechanical_design": "기계설계", "software": "소프트웨어 개발",
    "it_support": "IT 지원", "product_planning": "서비스 기획", "unclassified": "기타",
}
# DBA는 기존 DB_ROLE의 단어 경계와 별칭 규칙만 사용한다.
LABEL_CODES = {"".join(label.casefold().split()): code for code, label in ROLE_LABELS.items()
               if code != "database_admin"}


def role_code(name):
    """직무군 이름과 명확한 별칭만 변환한다. 해외영업 등 세부 직무는 넓히지 않는다."""
    if DB_ROLE.fullmatch(name.strip()):
        return "database_admin"
    key = "".join(name.casefold().split())
    if key in ("보안", "정보보호"):
        return "security"
    if key in ("서버개발", "서버개발자", "백앤드"):
        return "backend"
    if re.fullmatch(r"(?:프[론런]트엔드|frontend)(?:개발자?|엔지니어|developer|engineer)?", role_key(name)):
        return "frontend"
    if key in ("사무직", "일반사무", "일반사무직", "사무보조"):
        return "사무지원"
    if key in ("회계직", "회계담당", "회계담당자"):
        return "회계"
    return LABEL_CODES.get(key) or LABEL_CODES.get(role_key(name))


def role_category(title):
    """원 직무명은 보존하고 확실히 구분되는 것만 분류한다."""
    title = title or ""
    # 판매하는 제품의 영역을 채용 직무와 혼동하지 않는다.
    if "영업" in title and business_role(title) == "영업":
        return "영업"
    if DB_ROLE.search(title):
        return "database_admin"
    label = "".join(title.casefold().split())
    if label in LABEL_CODES:
        return LABEL_CODES[label]
    for category, pattern in ROLE_PATTERNS.items():
        if re.search(pattern, title, re.I):
            return category
    # 기존 업무별 분류가 구체적인 경우 일반적인 지원 직군보다 우선한다.
    return business_role(title) or next(
        (role for role, pattern in SUPPORT_ROLES.items() if re.search(pattern, title)), "unclassified")
