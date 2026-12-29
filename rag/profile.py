"""수집·검색·상담에서 공유하는 기술명과 자격증 표기."""
import re


def skill_key(text):
    value = text.strip().casefold()
    value = re.sub(r"\s*([123])\s*급$", r"\1급", value)
    return {"엑셀": "excel", "포토샵": "photoshop", "일러스트레이터": "illustrator",
            "파워포인트": "powerpoint"}.get(value, value)


CERTIFICATE = re.compile(
    r"산업안전기사|품질경영기사|공인노무사|(?<![a-z0-9])(?:CPIM|PMP|CPSM)(?![a-z0-9])|"
    r"전산(?:회계|세무)(?:\s*[12]\s*급)?|세무회계\s*[123]\s*급|재경관리사|물류관리사|유통관리사(?:\s*[123]\s*급)?|"
    r"무역영어(?:\s*[123]\s*급)?|컴퓨터활용능력(?:\s*[12]\s*급)?|국제무역사(?:\s*1\s*급)?|"
    r"정보처리(?:산업)?기사|정보보안기사|빅데이터분석기사|정보처리기능사|"
    r"(?<![a-z0-9])(?:SQLD|SQLP|ADsP|ADP|CCNA|CCNP|CKA|CISSP|ISTQB)(?![a-z0-9])", re.I)
TECH = re.compile(
    r"엑셀|더존|포토샵|일러스트레이터|파워포인트|(?<![a-z0-9])(?:Excel|SAP|ERP|GA4|CRM|SEO|Photoshop|Illustrator|Figma|PowerPoint|Tableau)(?![a-z0-9])|"
    r"(?<![a-z0-9])(?:PostgreSQL|MySQL|SQL|Python|JavaScript|Java|TypeScript|Kotlin|"
    r"Spring Boot|Spring|React|Vue|Node\.js|C\+\+|C#|Linux|AWS|Docker|Kubernetes|Kafka|"
    r"Git|PHP|RAG|FastAPI|Django|Redis|Firebase|Azure|GCP)(?![a-z0-9])", re.I)
