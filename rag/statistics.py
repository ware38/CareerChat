"""채용 포지션 단위의 키워드 통계. 원본 DB는 변경하지 않는다."""
import re
from collections import Counter, defaultdict
from functools import lru_cache

from database.connection import run
from rag.profile import CERTIFICATE, TECH, skill_key
from rag.occupations import BUSINESS, DB_ROLE, business_role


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
    "풀스택": r"풀스택|full[- ]?stack", "DBA": DB_ROLE.pattern,
    "데이터 엔지니어": r"(?:데이터|data)\s*(?:엔지니어|engineer)",
    "데이터 분석": r"데이터\s*분석|data analyst", "보안": r"보안|security",
    "모바일": r"모바일|안드로이드|android|ios", "AI·ML": r"(?<![a-z])(?:AI|ML)(?![a-z])|인공지능|머신러닝",
    "클라우드": r"클라우드|cloud", "웹 개발": r"(?:웹|web)\s*개발",
    "시스템 엔지니어": r"시스템\s*엔지니어", "QA": r"QA|테스터",
}


def group(role):
    return business_role(role) or next((name for name, pattern in ROLES.items() if re.search(pattern, role, re.I)), "기타")


def for_role(rows, role):
    """직무군 표와 같은 분류를 적용하고, 세부 직무명은 원래 제목에서 찾는다."""
    if not role or role == "전체":
        return rows
    names = ["DBA" if DB_ROLE.fullmatch(name) else name for name in role.split(" / ")]

    def matches(title, name):
        if name in BUSINESS or name in ROLES or name == "기타":
            return group(title) == name
        return name.casefold() in title.casefold()

    return [row for row in rows if any(matches(row["role"], name) for name in names)]


def keyword_key(term):
    """질문과 태그에서도 '정보처리 기사'와 '정보처리기사'를 같은 자격증으로 본다."""
    compact = "".join(term.split())
    return skill_key(compact if CERTIFICATE.fullmatch(compact) else term)


@lru_cache(maxsize=512)
def _pattern(key):
    # 원문에서 줄바꿈이 들어간 자격증도 찾되 SQL과 MySQL, SQLD는 구분한다.
    if re.fullmatch("[가-힣]+(?:[123]급)?", key):
        return re.compile(r"\s*".join(key))
    pattern = re.escape(key).replace(r"\ ", r"\s+")
    return re.compile(r"(?<![a-z0-9])" + pattern + r"(?![a-z0-9])", re.I)


def mentioned_keys(req, keys):
    """한 요건의 태그 또는 원문에서 확인한 키워드만 반환한다."""
    text = req.get("evidence") or ""
    tags = {keyword_key(tag) for tag in req.get("keywords", ())}
    # 엑셀과 Excel 등 기존 기술 별칭을 태그가 없는 원문에도 적용한다.
    tags.update(skill_key(word) for word in TECH.findall(text))
    return {key for key in keys if key in tags or _pattern(key).search(text)}


def frequencies(rows, keys, requirement_type=None):
    """필수와 우대에 중복으로 나와도 포지션별로 한 번만 센다."""
    counts = Counter()
    for row in rows:
        found = set()
        for req in row["requirements"]:
            if not requirement_type or req["kind"] == requirement_type:
                found.update(mentioned_keys(req, keys))
        counts.update(found)
    return counts


def _labels(rows, skill, certificates_only):
    """질문에 기술명이 없을 때만 기존 태그와 알려진 기술·자격증에서 순위 후보를 얻는다."""
    if skill:
        return {keyword_key(skill): skill}
    labels = {}
    for row in rows:
        for req in row["requirements"]:
            text = req.get("evidence") or ""
            compact = re.sub(r"(?<=[가-힣])\s+(?=[가-힣])", "", text)
            for word in CERTIFICATE.findall(compact) + TECH.findall(text):
                labels.setdefault(keyword_key(word), word)
            for tag in req.get("keywords", ()):
                labels[keyword_key(tag)] = tag
    if certificates_only:
        return {k: label for k, label in labels.items() if CERTIFICATE.fullmatch(k)}
    return labels


def summarize(rows, filters, *, group_by, skill=None, requirement_type=None, certificates_only=False):
    """도구가 검증한 직무·요건·키워드를 그대로 사용한다."""
    size_view = group_by == "company_size"
    scope = [filters[key] for key in ("track", "region", "employment", "role", "company_size", "sector")
             if filters.get(key) and filters[key] not in ("전체", "전국")]
    if filters.get("years") is not None and filters.get("track") == "경력":
        scope.append(f'{filters["years"]}년')
    scope.append({"required": "필수", "preferred": "우대"}.get(requirement_type, "필수·우대 합산"))
    groups = defaultdict(list)
    missing = 0
    for row in rows:
        name = "전체"
        if size_view:
            name = row["company_size"]
            if not name:
                missing += 1
                continue
        elif group_by == "role":
            name = group(row["role"])
        groups[name].append(row)

    lines = [" · ".join(scope) + f" | 대상 {len(rows)}개 포지션"]
    if size_view:
        lines.append(f"기업 구분 미확인 {missing}개 제외. 채용 사이트의 기업 구분을 기준으로 집계해요.")
    if not groups:
        return "\n\n".join(lines + ["해당 기업 구분을 확인할 수 있는 포지션이 없어요."])
    labels = _labels(rows, skill, certificates_only)
    lines += ["", "| 분류 | 포지션 수 | 키워드별 포지션 수와 비율 |", "|---|---:|---|"]
    for name, items in sorted(groups.items(), key=lambda p: (-len(p[1]), p[0])):
        freq = frequencies(items, labels, requirement_type)
        keys = labels if skill else sorted(freq, key=lambda k: (-freq[k], k))[:5 if group_by == "all" else 3]
        detail = ", ".join(f"{labels[k]} {freq[k]}개({freq[k]/len(items):.1%})" for k in keys)
        lines.append(f"| {name} | {len(items)} | {detail or '일치 키워드 없음'} |")
    return "\n".join(lines) + "\n\n요건의 태그 또는 원문을 확인하고 같은 포지션의 같은 키워드는 한 번만 세요."
