"""A등급 공고의 원문을 보존하면서 검색·평가용 역량을 식별한다."""
import re

from rag.profile import TECH, skill_key

CATEGORY = "competency"
# certification_scores.skill_id와 같은 지식은 같은 문자열 코드를 쓴다.
# 실무 작업은 별도 코드로 구분한다. 태그 자체는 지원자 점수가 아니다.
ALIASES = {
    "k8s": "k8s", "kubernetes": "k8s", "쿠버네티스": "k8s",
    "리눅스": "linux", "파이썬": "python", "자바": "java",
    "postgres": "postgresql", "스프링": "spring", "스프링부트": "spring_boot",
    "데이터베이스": "db", "rdbms": "db", "google cloud": "gcp",
    "데이터 모델링": "model", "데이터 분석": "analysis", "네트워크": "network",
    "정보보안": "security", "소프트웨어 공학": "cs", "sql 튜닝": "tuning",
    "sql 성능 최적화": "tuning", "c++": "cpp", "c#": "csharp",
    "더존": "douzone", "클라우드": "cloud", "머신러닝": "ml", "딥러닝": "dl",
    "데이터 전처리": "data_preprocessing", "데이터 시각화": "visualization",
    "통계 분석": "statistics", "데이터 수집": "data_collection", "데이터 마트": "data_mart",
    "데이터 아키텍처": "data_arch", "정보시스템 감사": "audit", "모의 침투 테스트": "pentest",
    "취약점 진단": "vulnerability_assessment", "보안 설정": "security_configuration",
    "협업": "collaboration", "커뮤니케이션": "communication", "소통": "communication",
    "협상": "negotiation", "비서 업무": "secretarial", "구매": "purchasing", "발주": "ordering",
    "영어": "english", "영문 이메일": "business_email", "일본어": "japanese", "중국어": "chinese",
    "인사관리": "hr", "총무": "administration", "급여관리": "payroll", "부가세": "vat",
    "법인세": "corporate_tax", "결산": "closing", "재무": "finance", "원가관리": "cost_control",
    "품질관리": "quality_control", "생산관리": "production", "도면": "drawing",
    "광고": "advertising", "영업": "sales", "영상 편집": "video_editing",
    "회계": "accounting", "세무": "tax", "마케팅": "marketing",
    "재고관리": "inventory", "무역": "trade", "물류": "logistics",
}
EXTRA = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(re.escape(k) for k in sorted(ALIASES, key=len, reverse=True))
    + r"|Cloud|LangChain|LangGraph|ML|DL|AI|QA|AutoCAD|CAD|PLC|GMP|Nginx|Tomcat|DB|API|Oracle|MariaDB|NoSQL|Terraform|JPA|LLM|Power BI|ETL|CI/CD)(?![a-z0-9])", re.I)
DB_ACTION = re.compile(r"(?:DB|데이터베이스)\s*(?:를\s*)?(설계|구축)(?:\s*(?:및|·|와|과)\s*(설계|구축))?", re.I)
ALTERNATIVE = re.compile(r"또는|혹은|중\s*(?:하나|[1한])|택\s*1|/|\bor\b", re.I)


def codes(text):
    found = set()
    for pattern in (TECH, EXTRA):
        for match in pattern.finditer(text):
            key = skill_key(match[0])
            found.add(ALIASES.get(key, key.replace(" ", "_").replace(".", "_").replace("/", "_")))
    if "spring_boot" in found:
        found.discard("spring")
    if "tuning" in found:
        found.discard("sql")
    for match in DB_ACTION.finditer(text):
        if "설계" in match.groups():
            found.add("db_design")
        if "구축" in match.groups():
            found.add("db_build")
    return sorted(found)


def split_evidence(text):
    """독립적인 기술 절만 분리한다. 선택지와 공통 서술어가 있는 조건은 한 표로 유지한다."""
    if ALTERNATIVE.search(text):
        return [text]
    parts = re.split(r"\s+및\s+", text)
    if len(parts) < 2 or not any(codes(p) for p in parts):
        return [text]
    groups = [parts[0]]
    for part in parts[1:]:
        if codes(groups[-1]) and codes(part) and re.search(r"경험|활용|수행|개발|운영|보유", groups[-1]):
            groups.append(part)
        else:
            groups[-1] += " 및 " + part
    return groups if len(groups) > 1 else [text]
