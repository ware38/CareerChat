"""채용 포지션 단위의 키워드 통계. 원본 DB는 변경하지 않는다."""
import re
from collections import Counter, defaultdict

from database.connection import run
from rag.profile import CERTIFICATE, TECH, skill_key
from rag.occupations import BUSINESS, business_role


def requested(text):
    return bool(re.search(r"통계|비율|비중|빈도|몇\s*%|몇\s*퍼센트|얼마나\s*(?:많|자주)|"
                          r"(?:많이|자주)\s*(?:요구|나오|등장)|(?:기술|역량|스택|자격증)\s*(?:순위|top)|"
                          r"(?:기업\s*규모|기업\s*구분|직무)\s*별.*(?:기술|역량|스택|자격증|비교|분포)", text, re.I))


def fill_sizes(db, rows):
    missing = {r["posting_id"]: r["company"] for r in rows if not r["company_size"]}
    if not missing:
        return
    sizes = defaultdict(set)
    ids = list(missing)
    for i in range(0, len(ids), 400):
        batch = ids[i:i+400]
        sql = "SELECT posting_id,raw_text FROM documents WHERE doc_type='posting' AND posting_id IN (" + ",".join(["%s"]*len(batch)) + ")"
        for doc in run(db, sql, batch):
            pid = doc["posting_id"]
            name = re.sub(r"㈜|\(주\)|주식회사", "", missing[pid]).strip()
            if not name:
                continue
            intro = (r"(?m)^[ \t]*(?:㈜|\(주\)|주식회사)?[ \t]*" + re.escape(name)
                     + r"(?:㈜|\(주\))?(?:은|는) [^\n.]{0,160}?규모의 (?:고용노동부에서 선정한 )?"
                       r"(대기업 계열사·자회사|대기업|중견기업|중소기업|강소기업)입니다")
            sizes[pid].update(re.findall(intro, doc["raw_text"]))
    for row in rows:
        values = sizes[row["posting_id"]]
        if not row["company_size"] and len(values) == 1:
            row["company_size"] = next(iter(values))


ROLES = {
    "백엔드": r"백엔드|back[- ]?end", "프론트엔드": r"프론트엔드|front[- ]?end",
    "풀스택": r"풀스택|full[- ]?stack", "DBA": r"DBA|데이터베이스\s*관리자",
    "데이터 엔지니어": r"(?:데이터|data)\s*(?:엔지니어|engineer)",
    "데이터 분석": r"데이터\s*분석|data analyst", "보안": r"보안|security",
    "모바일": r"모바일|안드로이드|android|ios", "AI·ML": r"(?<![a-z])(?:AI|ML)(?![a-z])|인공지능|머신러닝",
    "클라우드": r"클라우드|cloud", "웹 개발": r"(?:웹|web)\s*개발",
    "시스템 엔지니어": r"시스템\s*엔지니어", "QA": r"QA|테스터",
}


def group(role):
    return business_role(role) or next((name for name, pattern in ROLES.items() if re.search(pattern, role, re.I)), "기타")


SIZE_TERMS = re.compile(r"대기업 계열사·자회사|중소기업|중견기업|대기업|강소기업|벤처기업|외국계|공기업|공공기관")


def by_size(text):
    return bool(re.search(r"기업\s*규모|기업\s*구분|회사\s*규모", text) or SIZE_TERMS.search(text))


def for_role(rows, role):
    """통계는 직무군별로 구분한다. 의미 검색 순위는 분모에 사용하지 않는다."""
    if not role or role == "전체":
        return rows
    def matches(title, name):
        if name in BUSINESS:
            return business_role(title) == name
        return re.search(ROLES.get(name, re.escape(name)), title, re.I)
    names = role.split(" / ")
    return [row for row in rows if any(matches(row["role"], name) for name in names)]


def keywords(row, kinds=()):
    """한 포지션에 같은 기술이 여러 번 나와도 한 번만 센다."""
    return {skill_key(k) for req in row["requirements"] if not kinds or req["kind"] in kinds
            for k in req["keywords"]}


def summarize(rows, text, filters):
    size_view = by_size(text)
    role_view = bool(re.search(r"직무\s*별", text))
    role = filters.get("role")
    if not role and not role_view:
        subject = CERTIFICATE.sub("", text)
        role = business_role(subject) or next((name for name in ROLES if name in subject), None)
    scope = []
    for key in ("track", "region", "employment"):
        value = filters.get(key)
        if value and value not in ("전체", "전국"):
            scope.append(value)
    if filters.get("years") is not None and filters.get("track") == "경력":
        scope.append(f'{filters["years"]}년')
    if role and role != "전체":
        scope.append(role)
    rows = for_role(rows, role)
    if not rows:
        return "해당 조건에 맞는 포지션이 없어 통계를 계산할 수 없어요."
    kinds = [k for k, name in (("required","필수"), ("preferred","우대")) if name in text]
    scope.append("필수" if kinds == ["required"] else "우대" if kinds == ["preferred"] else "필수·우대 합산")
    tags = {skill_key(k): k for r in rows for q in r["requirements"] for k in q["keywords"]}
    asked = TECH.findall(text) + CERTIFICATE.findall(text)
    other = re.findall(r"(?<![a-z0-9])(?:[a-z][a-z0-9+#.-]*(?:/[a-z]+)?)(?![a-z0-9])", text, re.I)
    for word in other:
        if word.casefold() in ("top","dba","qa","backend","frontend","data","engineer","analyst","end","back","front") or (
                role in BUSINESS and re.fullmatch(BUSINESS[role], word, re.I)):
            continue
        if not any(word.casefold() in tag.casefold().split() for tag in asked):
            asked.append(word)
    selected = list(dict.fromkeys(skill_key(k) for k in asked))
    for k in asked:
        tags[skill_key(k)] = k
    groups = defaultdict(list)
    missing = 0
    sizes = SIZE_TERMS.findall(text)
    for r in rows:
        if size_view and not r["company_size"]:
            missing += 1
            continue
        if sizes and r["company_size"] not in sizes and not (
                ("외국계" in sizes and r["company_size"].startswith("외국계("))
                or (r["company_size"] == "국내 공공기관·공기업" and {"공기업","공공기관"}.intersection(sizes))):
            continue
        key = " · ".join(x for x in (r["company_size"] if size_view else None,
                                     group(r["role"]) if role_view else None) if x) or "전체"
        keys = keywords(r, kinds)
        if "자격증" in text and not selected:
            keys = {k for k in keys if CERTIFICATE.fullmatch(tags[k])}
        groups[key].append(keys)
    lines = [" · ".join(scope) + f" | 대상 {len(rows)}개 포지션"]
    if size_view:
        lines.append(f"기업 구분 미확인 {missing}개 제외. 채용 사이트의 기업 구분을 기준으로 집계해요.")
    if not groups:
        return "\n\n".join(lines + ["해당 기업 구분을 확인할 수 있는 포지션이 없어요."])
    lines += ["", "| 분류 | 포지션 수 | 키워드별 포지션 수와 비율 |", "|---|---:|---|"]
    for name, items in sorted(groups.items(), key=lambda p: (-len(p[1]), p[0])):
        freq = Counter(k for ks in items for k in ks)
        keys = selected or sorted(freq, key=lambda k: (-freq[k], k))[:3 if role_view or size_view else 5]
        detail = ", ".join(f"{tags[k]} {freq[k]}개({freq[k]/len(items):.1%})" for k in keys)
        lines.append(f"| {name} | {len(items)} | {detail or '일치 키워드 없음'} |")
    return "\n".join(lines) + "\n\n같은 포지션의 같은 키워드는 한 번만 세요. 여러 키워드가 겹쳐 비율 합계는 100%를 넘을 수 있어요."
