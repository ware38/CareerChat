"""질문에 명시한 조건과 선택 번호를 추출한다."""
import re

from rag.occupations import SPECIALTIES, business_role
from rag.profile import CERTIFICATE


ORDINALS = {"첫":1,"한":1,"두":2,"세":3,"네":4,"다섯":5,"여섯":6,"일곱":7}
AREAS = "서울 부산 광주 대구 전남 울산 경기 인천 세종 대전 충남 충북 경북 경남 강원 제주 전북 전국".split()
DATA_ROLES = {
    "DBA": r"(?<![a-z])DBA(?![a-z])|데이터베이스\s*관리자|database\s*administrator",
    "데이터 엔지니어": r"데이터\s*엔지니어|data[\s-]*engineer",
    "데이터 분석": r"데이터\s*분석가|data[\s-]*analyst",
}


def explicit(text):
    """사용자가 직접 지정한 번호, 전형, 지역을 우선한다."""
    data = {}
    ids = [int(n) if n else ORDINALS[k] for n,k in re.findall(
        r"(\d+)\s*번(?:째)?|(첫|한|두|세|네|다섯|여섯|일곱)\s*번째", text)]
    if ids:
        data["numbers"] = list(dict.fromkeys(ids))
    priority = re.search(r"(보유\s*역량|기술\s*스택|기술|스킬|역량|직무|근무지|지역)(?:을|를|이|가)?\s*(?:최우선|우선|위주|중심|중시)", text)
    if priority:
        name = priority[1]
        data["priority"] = "근무지" if name in ("지역","근무지") else "직무" if name == "직무" else "보유 역량"
    for area in AREAS:
        if area in text:
            soft = re.search(rf"{area}(?:에서|을|를|이|가|쪽)?\s*(?:최우선|우선|선호)|(?:가능하면|가급적|우선)\s*{area}", text)
            only = re.search(rf"{area}(?:에서)?만", text)
            data.update(region=area, prefer=bool(soft and not only and area != "전국"))
            break
    years = re.search(r"(?:경력\s*(\d+)\s*년|(\d+)\s*년\s*(?:차|경력))", text)
    if years:
        data.update(track="경력", years=int(years[1] or years[2]))
    elif "신입" in text and "경력" not in text:
        data["track"] = "신입"
    elif "경력" in text and "신입" not in text and re.search(r"경력(?:직|자|으로|만|은|이면)",text):
        data["track"] = "경력"
    for kind in ("채용연계형 인턴","정규직","계약직","인턴"):
        if kind in text:
            data["employment"] = kind
            break
    reset = r"\s*(?:조건|제한|필터)?\s*(?:은|는|을|를)?\s*(?:풀어|해제|없애|빼줘|무관|상관없|전체)"
    for field, label, default in (("region","지역|근무지","전국"), ("employment","고용형태|고용 형태","전체"),
                                  ("role","직무","전체"), ("track","경력|전형","전체")):
        if re.search(r"(?:" + label + ")" + reset, text):
            data[field] = default
            if field == "region":
                data["prefer"] = False
    roles = [role for role, pattern in DATA_ROLES.items() if re.search(pattern, text, re.I)]
    specialties = [role for role, pattern in SPECIALTIES.items() if re.search(pattern, text, re.I)]
    if len(specialties) == 1 and not roles and not re.search("말고|제외|빼고|아니라", text):
        data.setdefault("role", specialties[0])
    if len(roles) > 1:
        remaining = [r for r in roles if not re.search(
            "(?:" + DATA_ROLES[r] + r")(?:은|는|이|가)?\s*(?:말고|제외|빼고|아니라)", text, re.I)]
        if remaining:
            data.setdefault("role", " / ".join(remaining))
    return data


def offline_plan(text):
    info = explicit(text)
    override = info.get("role")
    info["intent"] = ("compare" if "비교" in text else "detail" if "numbers" in info or
                      re.search("필수|우대|자격|필요|보완|부족|더 준비|미확인|조건은",text) else "search")
    if re.search("다시 추천|전체 공고|전체 포지션",text) or ("priority" in info and "numbers" not in info):
        info["intent"] = "search"
    for term in ("클라우드 SE","필드 엔지니어","기술 컨설팅","상주 엔지니어","기술영업","백엔드","프론트엔드","DBA","데이터 분석"):
        if term.lower() in text.lower():
            info["role"] = term
            break
    if re.search(r"\bback[- ]?end",text,re.I):
        info["role"] = "백엔드"
    if re.search(r"데이터베이스\s*관리자|database\s*administrator", text, re.I):
        info["role"] = "DBA"
    elif re.search(r"데이터\s*엔지니어|data[\s-]*engineer", text, re.I):
        info["role"] = "데이터 엔지니어"
    elif re.search(r"데이터\s*분석가|data[\s-]*analyst", text, re.I):
        info["role"] = "데이터 분석"
    occupation = business_role(CERTIFICATE.sub("", text))
    if occupation and "role" not in info:
        info["role"] = occupation
        if re.search("추천|찾아|공고 보여",text) and "numbers" not in info and "비교" not in text:
            info["intent"] = "search"
    if re.search("모든 직무|직무 무관|직무 전체",text):
        info["role"] = "전체"
    if override:
        info["role"] = override
    words = CERTIFICATE.findall(text) + re.findall(r"(?<![a-z0-9])SQL(?![a-z0-9])|VPN|네트워크|클라우드|서버|컨설팅|영업|Docker|Kubernetes|Kotlin|Python|Java(?!Script)|Spring|Kafka|AWS|PHP",text,re.I)
    if words:
        info["topic"] = " ".join(words)
        if re.search("있어|있고|가진|갖고|보유|땄|해봤", text):
            info["skills"] = [w for w in words if w not in ("영업", "컨설팅", "클라우드", "네트워크", "서버")]
    return info

def role_key(role):
    value = re.sub(r"[\s·/-]+", "", role.casefold()).replace("backend", "백엔드")
    value = value.replace("데이터베이스관리자", "dba").replace("databaseadministrator", "dba")
    value = value.replace("dataengineer", "데이터엔지니어").replace("dataanalyst", "데이터분석")
    value = value.replace("데이터분석가", "데이터분석")
    return re.sub(r"(?:백엔드)+(?:개발자?|엔지니어|developer|engineer)?", "백엔드", value)


def reference_role(text, last_role):
    plan = offline_plan(text)
    if any(k in plan for k in ("numbers", "region", "track", "employment", "priority")):
        return None
    if re.search(r"추천|비교|(?<!경영)지원|합격|적합|판정|내가|내\s*스펙|보유|있는데|(?:이|그|저|선택한)\s*공고|해당|일정|로드맵|찾아줘|공고\s*보여", text):
        return None
    if not re.search(r"역량|스킬|기술\s*스택|자격증|필요한\s*기술|우대사항|무엇을\s*준비|뭘\s*준비", text):
        return None
    role = plan.get("role")
    if not role and re.fullmatch(r"(?:그럼\s*)?(?:자격증|우대사항|기술\s*스택|역량)(?:은|는)?[?？! ]*", text):
        role = last_role
    return role if role != "전체" else None
