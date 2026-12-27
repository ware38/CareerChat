"""직무 조건의 구역을 원문 위치로 식별한다. 모호한 합성 제목은 분류하지 않는다."""
import re


REQUIRED = (
    r"(?:공통|필수)?(?:지원자격|(?:자격|필수|필요|지원)(?:요건|조건)|필수(?:사항|역량))"
    r"|이런(?:분|분들)(?:을찾아요|을찾습니다|을찾고있어요|과함께하고싶어요)"
    r"|이런경험을가지신분을찾고있어요|requirements?|qualifications?|musthave"
)
PREFERRED = (
    r"우대(?:요건|조건|사항|자격|역량)|이런(?:경험이있으면|경험이있다면|분이면|분이라면)"
    r"(?:더욱|더)?(?:좋아요|환영해요)|preferred(?:qualifications)?|nicetohave|plus"
)
END = (
    r"근무지|직무내용|직무소개|참고사항|복지및혜택|처우및복리후생|급여|"
    r"이런기술이필요해요|이런조건에서근무할예정이에요|함께하면이런점들이좋아요|근무형태|근무조건및근무처|"
    r"(?:담당|주요)업무|복리후생|근무(?:조건|환경)|전형(?:절차|과정|방법)|지원(?:및채용절차|방법)"
    r"|제출서류|유의사항|기타사항|기술(?:스택|환경)|이런툴을사용해요|채용절차|전형안내"
    r"|benefits|responsibilities|conditions|채용프로세스|모집절차|혜택및복지"
    r"|모집안내|모집인원|지원방법및전형절차는|근무시간|고용형태"
    r"|복지사항|복지및근무환경|근무조건및환경|복지혜택|근무조건및복리후생|채용전형절차"
    r"|문의처|문의사항|채용문의|접수방법|접수기간|접수기간및방법|지원안내|근무지역|근무장소|급여조건"
    r"|근무조건및전형절차|근무조건및복지|전형일정|지원전반드시확인해주세요|지원절차|채용과정"
)
LABELS = [(kind, re.compile(pattern)) for kind, pattern in
          (("required", REQUIRED), ("preferred", PREFERRED), ("end", END))]
BRACKET = re.compile(r"\[([^\]\n]{1,42})\]")
INLINE = re.compile(r"(?<!\S)(?:자격|우대|필수)\s*(?:요건|조건|사항)(?=\s*ㆍ)")


def label(text):
    key = re.sub(r"[\s■▶◆●※#ㆍ•·:：!\-✔✅]", "", text.casefold())
    key = re.sub(r"^(?:requirements(?=지원자격)|preferred(?=우대사항))", "", key)
    key = re.sub(r"^\d[.)](?=근무조건|전형절차|지원방법|제출서류)", "", key)
    for kind, pattern in LABELS:
        if pattern.fullmatch(key):
            return kind


def sections(raw):
    headers = []
    for line in re.finditer(r"(?m)^.+$", raw):
        value = line[0]
        kind = label(value)
        if kind:
            headers.append((line.start(), line.end(), kind))
            continue
        for match in sorted([*BRACKET.finditer(value), *INLINE.finditer(value)], key=lambda m:m.start()):
            kind = label(match[0].strip("[]"))
            if kind:
                headers.append((line.start()+match.start(), line.start()+match.end(), kind))
    for i, (start, stop, kind) in enumerate(headers):
        if kind == "end":
            continue
        end = headers[i+1][0] if i+1 < len(headers) else len(raw)
        if end == stop or not raw[stop:end].strip():
            if i+1 < len(headers) and headers[i+1][2] == kind:
                continue
        yield kind, raw[start:stop].strip(), raw[stop:end]


def merge_duplicates(data):
    """동일한 근거를 기술별로 쪼갠 경우에만 키워드를 합친다."""
    job, = data["jobs"]
    merged = {}
    for req in job["requirements"]:
        key = req["kind"], req["applies_to"], req["evidence"]
        if key not in merged:
            merged[key] = dict(req)
        else:
            item = merged[key]
            item["name"] = " ".join(item["evidence"].split())
            item["keywords"] = sorted(set(item["keywords"]) | set(req["keywords"]))
    return dict(data, jobs=[dict(job, requirements=list(merged.values()))])


TECH = re.compile(
    r"(?<![a-z0-9])(?:SQL Server|T-SQL|PostgreSQL|MySQL|Oracle|RDBMS|SQL|Python|JavaScript|"
    r"Java|Spring|TypeScript|React|Vue\.js|Node\.js|Linux|AWS|Azure|GCP|Docker|Kubernetes|"
    r"Git|CI/CD|LLM|AI|API|DB|Redis|Kafka|Excel|Power BI|Tableau|ETL|DW|Databricks|"
    r"Snowflake|BigQuery|Redshift|Athena|MariaDB|NoSQL|Vue|MSA|REST API)(?![a-z0-9])", re.I)


def restore_preferred(data):
    """단일 우대 구역의 독립된 문장만 보완한다. 기존 근거는 변경하지 않는다."""
    job, = data["jobs"]
    groups = [body for kind, _, body in sections(data["raw_text"]) if kind == "preferred"]
    if len(groups) != 1 or job["career"] == "신입·경력":
        return data
    reqs = job["requirements"]
    if not any(r["kind"] == "required" for r in reqs):
        return data
    extra = []
    for line in re.split(r"\n|(?<=\s)ㆍ(?=\s)", groups[0]):
        ev = line.lstrip(" \tㆍ•▪●-").strip()
        if not ev or any(ev in r["evidence"] or r["evidence"] in ev for r in reqs + extra):
            continue
        if not 6 <= len(ev) <= 240 or not re.search(
                r"(?:신 분|는 분|지원자|경험자?|보유자|가능자|우수자|사용 가능|기본 이해|개발 역량|전공)[.!]?$", ev):
            continue
        if re.search(r"필수|제외|불가|신입|경력직|지원\s*자격|^\W|^(?:또는|혹은|및|단,)", ev):
            continue
        extra.append(dict(kind="preferred", applies_to="공통", evidence=ev, name=ev,
                          keywords=sorted(set(TECH.findall(ev)))))
    return dict(data, jobs=[dict(job, requirements=reqs + extra)])


YEAR = re.compile(r"(?<!\d)(\d{1,2})\s*년(?!\s*\d+\s*월)")


def career_source(raw):
    """경력 연수 대조용 사본에서 학제, 계약기간, 별도 우대 구역의 연수만 제외한다."""
    blocks = list(sections(raw))
    if [k for k, _, _ in blocks] == ["required", "preferred"]:
        _, header, body = blocks[1]
        if raw.count(header + body) == 1 and not re.search(r"필수|지원\s*자격|자격\s*요건", body):
            raw = raw.replace(header + body, header + YEAR.sub(" ", body), 1)
    return re.sub(
        r"(?<!\d)[234]\s*년제(?=\s*(?:대학|대졸|학사|졸업|이상|전문|학위))"
        r"|(?:대학(?:교)?[ \t]*졸업|대졸)[ \t]*\([ \t]*(?:2[,·][ \t]*)?[234][ \t]*년(?:제|[ \t]*이상)?[ \t]*\)"
        r"|근무형태[ \t]*[:：][ \t]*계약직[ \t]*\(?[12]년(?!\s*(?:이상|이하|경력|근무\s*경험))", " ", raw)


def shared_years(text):
    """두 업종에 동일한 직무와 연차 하한이 붙는 형식만 허용한다."""
    sector = r"(?:의료기기|헬스케어|바이오|제약|식품|화장품|유통|물류|제조|금융|보험|IT|정보보안)"
    match = re.fullmatch(
        rf"{sector}\s+또는\s+{sector}\s+(?:해외영업|영업|마케팅|개발|관련|실무)\s*경력\s*([1-9]\d?)\s*년\s*이상",
        text.strip())
    return int(match[1]) if match else None


def career_issue(raw, job):
    """단일 경력 전형의 명확한 하한·상한이 원문과 모두 일치하는 경우만 허용한다."""
    raw = career_source(raw)
    bounds = job["experienced_min_years"], job["experienced_max_years"]
    if not YEAR.search(raw):
        return bounds != (None, None)
    if job["career"] != "경력" or "신입" in raw:
        return True
    found = {}
    for req in job["requirements"]:
        text = career_source(req["evidence"])
        if req["kind"] == "preferred":
            continue
        if not YEAR.search(text):
            continue
        if req["kind"] != "required" or (not shared_years(text) and re.search(
                r"준하는|상응|대체|또는|\bor\b|학위|졸업|년제", text, re.I)):
            return True
        for num, limit in re.findall(r"(?<![\d.~～-])(\d{1,2})\s*년\s*(이상|이하|↑)", text):
            if limit == "↑":
                limit = "이상"
            if limit in found:
                return True
            found[limit] = int(num)
    return (len(found) != len(YEAR.findall(raw)) or
            bounds != (found.get("이상"), found.get("이하")))
