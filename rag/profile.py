"""현재 대화에서 사용자가 밝힌 정보만 v3 프로필에 반영한다."""
import re
from copy import deepcopy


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
MAJOR = re.compile(r"(?:전공(?:은|이)?\s*[:：]?\s+|전공[:：])([가-힣A-Za-z·&]{2,30}?)(?:이야|이고|입니다|이에요|예요|(?=[,.\s]|$))"
                   r"|([가-힣A-Za-z·&]{2,30}?)\s*(?:전공(?:자|이고|이야|입니다|이에요|으로|(?=[,.\s]|$))|학과(?:에 재학|이고|야|입니다|(?=[,.\s]|$)))")
GPA = re.compile(r"(?:학점|GPA)(?:은|는|이)?\s*[:：]?\s*(?:(\d(?:\.\d+)?)\s*만점에?\s*)?"
                 r"(\d(?:\.\d+)?)(?!\d)(?:\s*/\s*(\d(?:\.\d+)?))?", re.I)
NEGATIVE = re.compile(r"없|아니|아닌|못\s*땄|빼|삭제|제거|취소|미보유")
INTENT = re.compile(r"준비|예정|취득하고 싶|공부|배우고 싶|있어야|있으면|있나요|있을까|필요|필수|우대")
POSITIVE = re.compile(r"보유|있어|있고|있습니다|땄|취득|합격|사용해|써봤|할 수 있|가능|다룰|해봤|활용해")


def update(facts, text, suggested=()):
    """명시적으로 말한 항목을 누적하고 부정하거나 정정한 항목을 제거한다."""
    if isinstance(suggested, list):
        extra = [s.strip() for s in suggested if isinstance(s, str) and 1 < len(s.strip()) <= 40]
    else:
        extra = []
    text = re.sub(r"(있고|없고|말고|아니라|했어|땄고|보유하고|취득했고)(?=\s)", r"\1;", text)
    for part in re.split(r"\.(?=\s|$)|[!\n;]", text):
        part = part.strip()
        if not part or (part.endswith("?") and not re.search(r"추천|찾아|바꿔|지워|삭제|정정", part)):
            continue
        major = MAJOR.search(part)
        if major and not re.search(r"필수|우대|지원 가능|(?:어떤|무슨|관련)\s*전공", part):
            facts["major"] = major[1] or major[2]
        grade = GPA.search(part)
        if grade and not re.search("이상|이하|필수|컷|최소", part):
            scale = float(grade[1] or grade[3] or facts.get("gpa_scale", 5))
            if 0 <= float(grade[2]) <= scale <= 5 and scale > 0:
                facts["gpa"] = float(grade[2])
                if grade[1] or grade[3]:
                    facts["gpa_scale"] = scale
        project = re.search(r"(?:프로젝트\s*[:：]\s*|프로젝트는\s+)([^,]{2,100})", part)
        if not project:
            project = re.search(r"(?:^|,\s*)([^,]{2,80}?)\s*프로젝트(?:를|도)?\s*(?:진행했|했|해봤|만들|완료|개발했|참여했)", part)
        if project and not INTENT.search(part):
            name = project[1].strip()
            if name not in facts.setdefault("projects", []):
                facts["projects"].append(name)
        for clause in re.split(r",\s*(?=[^,]*(?:없|빼|삭제|준비|공부|필수|우대|프로젝트))", part):
            remove = NEGATIVE.search(clause) or "말고" in clause
            if INTENT.search(clause) and not re.search("빼|삭제|제거", clause):
                continue
            listed = re.search(r"(?:기술 스택|스킬|자격증)\s*[:：]", clause)
            terms = CERTIFICATE.findall(clause) + TECH.findall(clause)
            for s in extra:
                if (re.search(r"(?<![a-z0-9])" + re.escape(s) + r"(?![a-z0-9])", clause, re.I)
                        and s.casefold() not in {t.casefold() for t in terms}):
                    terms.append(s)
            for value in terms:
                key = "certificates" if CERTIFICATE.fullmatch(value) else "skills"
                known = facts.get(key, [])
                if remove:
                    if known:
                        facts[key] = [s for s in known if skill_key(s) != skill_key(value)]
                elif listed or POSITIVE.search(clause) or "추가해" in clause or value in extra:
                    if skill_key(value) not in {skill_key(s) for s in known}:
                        facts.setdefault(key, []).append(value)


def snapshot(facts, filters):
    result = deepcopy(facts)
    if filters.get("track") in ("신입", "경력"):
        result["career"] = filters["track"]
    if filters.get("track") == "경력" and filters.get("years") is not None:
        result["experience_years"] = filters["years"]
    if filters.get("prefer") and filters.get("region") not in (None, "전국"):
        result["preferences"] = {"location": [filters["region"]]}
    return result


def describe(profile):
    labels = {"major": "전공", "career": "지원 전형", "skills": "기술",
              "certificates": "자격증", "projects": "프로젝트"}
    lines = []
    for key, label in labels.items():
        value = profile.get(key)
        if value:
            lines.append(f"{label} · " + (", ".join(value) if isinstance(value, list) else value))
    if "gpa" in profile:
        lines.append(f"학점 · {profile['gpa']}" + (f" / {profile['gpa_scale']}" if "gpa_scale" in profile else ""))
    if "experience_years" in profile:
        lines.append(f"경력 · {profile['experience_years']}년")
    return "  \n".join(lines) or "아직 입력한 정보가 없어요."
