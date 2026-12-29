"""공고에는 시·도 약칭과 정식 명칭이 섞여 있다. 권역은 검색 시에만 확장한다."""
import re

GROUPS = {}
for names, provinces in [
    ("수도권", "서울 경기 인천"),
    ("서울경기권 서울경기 경기서울권 경기서울", "서울 경기"),
    ("영남 영남권 경상 경상도 경상권 경상도권", "부산 대구 울산 경북 경남"),
    ("호남 호남권 전라 전라도 전라권 전라도권", "광주 전북 전남"),
    ("충청 충청도 충청권 충청도권", "대전 세종 충북 충남"),
    ("부울경 동남권", "부산 울산 경남"),
    ("대경권 대구경북", "대구 경북"),
    ("강원권", "강원"), ("제주권", "제주"),
]:
    for name in names.split():
        GROUPS[name] = provinces.split()

ALIASES = {
    "서울특별시": "서울", "세종특별자치시": "세종", "경기도": "경기",
    "전북특별자치도": "전북", "강원특별자치도": "강원", "제주특별자치도": "제주",
    "충청남도": "충남", "충청북도": "충북", "전라남도": "전남", "전라북도": "전북",
    "경상남도": "경남", "경상북도": "경북", "강원도": "강원", "제주도": "제주",
}
for city in "서울 인천 부산 울산 대구 광주 대전 세종".split():
    ALIASES[city + "시"] = city
    if city not in ("서울", "세종"):
        ALIASES[city + "광역시"] = city
AREAS = sorted(set(GROUPS) | set(ALIASES) | set(ALIASES.values()) | {"전국"}, key=len, reverse=True)
AREA = re.compile(r"(?<![가-힣])(" + "|".join(AREAS) + r")(?=$|[^가-힣]|에서|근무|공고|채용|신입|경력|지역|쪽|으로|로|만|은|는|에|과|와|이나|또는|내|도\b)")


# 시·도 이름을 나열한 경우에만 합친다. 경기 광주시 같은 상세 주소는 유지한다.
SEOUL_GYEONGGI = re.compile(
    r"(?<![가-힣])(?:서울(?:특별시|시)?\s*(?:[,·/&+]|과|와|및|또는)?\s*경기(?:도)?"
    r"|경기(?:도)?\s*(?:[,·/&+]|과|와|및|또는)?\s*서울(?:특별시|시)?)(?:\s*권)?"
    r"(?=$|[^가-힣]|에서|근무|공고|채용|신입|경력|지역|쪽|으로|로|만|은|는|에)"
)


def region_text(text):
    return SEOUL_GYEONGGI.sub("서울경기권", text)


def normalized(value):
    value = value.strip()
    for name, short in ALIASES.items():
        if value.startswith(name):
            return short + value[len(name):]
    return value


def matches(location, region):
    if not region or region == "전국":
        return True
    for place in re.split(r"[,·/;|\n]", location or ""):
        city = normalized(place)
        if city.startswith("나주"):
            city = "전남 " + city
        for term in re.split(r"[,·/;|]", region_text(region)):
            term = normalized(term)
            if term and city.startswith(tuple(GROUPS.get(term, [term]))):
                return True
    return False


def simple_search(text):
    """지역·전형·고용형태만 명시한 검색. 직무나 추가 조건이 있으면 Tool Calling에 맡긴다."""
    text = region_text(text)
    found = AREA.findall(text)
    if not found or not re.search("공고|채용|찾아|검색|추천|보여", text):
        return None
    rest = AREA.sub(" ", text)
    filters = {"location": ", ".join(dict.fromkeys(found))}
    for key, pattern in (("career", "신입|경력직?"), ("employment_type", "정규직|계약직|인턴")):
        values = re.findall(pattern, rest)
        if len(values) > 1:
            return None
        if values:
            filters[key] = values[0].replace("경력직", "경력")
            rest = rest.replace(values[0], " ")
    if re.sub(r"[\s,.?!·/]|에서|근무|지역|쪽|공고|채용|모집|일자리|검색|추천|찾아|보여|알려|주세요|줘요?|해|를|을|만|좀|또는|이나|과|와", "", rest):
        return None
    return filters
