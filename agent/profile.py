"""같은 대화에서 화면이 넘겨주는 profile 딕셔너리만 사용한다."""
import re

from agent.conditions import UNCERTAIN, project_clauses
from agent.tools import LookupFilters
from rag.profile import CERTIFICATE, TECH, skill_key
from rag.recommend import conditions, embedding_query, requested_role
from rag.skill_match import OTHER_PERSON, WORK

FIT_GUIDE = "보유 기술, 자격증 또는 프로젝트 경험을 알려 주시면 직무적합도를 비교할 수 있어요."

# 자기소개로 끝나는 '경력 N년'만 복구한다. 공고의 연수 범위와 특정 업무 기간은 별개다.
CAREER_INTRO = re.compile(
    r"(?:총\s*)?경력(?:은|이)?\s*(\d{1,2}(?:\.\d+)?)\s*년(?:차)?"
    r"(?:이야|입니다|이에요|이고|인데요?)(?=$|[\s,.!])"
)

# Node.js와 1.5년의 점은 유지하고 "운영했습니다.AWS"는 두 문장으로 나눈다.
SENTENCE = re.compile(r"[\n;!]+|(?<=[가-힣])\.|\.(?=\s|$)")
COMPLETED = re.compile(
    rf"(?:(?:{WORK.pattern}|리뷰|협업|수행|담당|개선|기획|진행|완료|수강|수료|이수|업무도?)(?:을|를)?\s*(?:직접\s*)?"
    r"(?:(?:했|하였|해\s*봤|맡았)(?:어요?|습니다|다|음|는데요?)|한\s*(?:경험|적)이?\s*있(?:어요?|습니다|다))"
    r"|(?:만들었|(?:강의|강좌|수업)(?:를|을|만)?\s*들었)(?:어요?|습니다|다|는데요?))(?=$|[,\s])"
)
ACQUIRED = re.compile(
    rf"(?:(?:저는|제가|나는|내가|그리고)\s*)?(?P<cert>{CERTIFICATE.pattern})"
    r"(?:\s*자격증)?(?:을|를)?\s*취득(?:했|하였)(?:고|으며|어요?|습니다|다|음)(?=$|[\s,])", re.I
)
NOT_MY_WORK = re.compile(
    rf"{OTHER_PERSON.pattern}|공고|지원자|채용|예시|예를\s*들|"
    r"고\s*싶|하는\s*법|하기\s*위해|좋겠|(?<![가-힣])(?:안|못)\s+|"
    r"(?:공부|강의|수강|학습|시험|교육)(?:을|를)?\s*완료|"
    r"[?@]|https?://|\d{2,3}[-. ]?\d{3,4}[-. ]?\d{4}"
)


def requests_analysis(message):
    """저장 요청이나 진행 중인 상담에 선택한 공고의 재평가 요청이 함께 있는지 확인한다."""
    compact = "".join(message.split())
    return bool(re.search(
        r"(?:재분석|다시분석|지원조건(?:을)?분석|적합도(?:를|가|는)?(?:다시)?(?:계산|확인|분석|비교|알려))"
        r"(?:해|해줘|해주세요|줘|주세요|부탁해|해줄래)?[요.!?~]*$", compact))


def _work_key(value):
    # 비교할 때만 쉼표를 공백으로 본다. 숫자 사이의 쉼표와 Node.js 등의 점은 유지한다.
    value = re.sub(r"(?<!\d)[,，]|[,，](?!\d)", " ", value)
    key = " ".join(value.casefold().split()).rstrip(".!")
    return re.sub(r"했(?:어요?|습니다|음)$", "했다", key)


def _report_key(sentences):
    """여러 문장을 한 번에 요약한 경우에만 주어 생략과 연결 어미의 차이를 허용한다."""
    keys = []
    for sentence in sentences:
        if sentence.strip():
            key = re.sub(r"^(?:나는|내가|저는|제가)\s+", "", _work_key(sentence))
            keys.append(re.sub(r"했(?:으며|고)(?=\s)", "하고", key))
    return keys


STACK_PREFIX = re.compile(
    rf"(?:{TECH.pattern})(?:\s*(?:와|과|및|·)\s*(?:{TECH.pattern}))*\s*(?:으)?로\s+", re.I
)


def _short_work_key(work):
    """수강 이력과 기술명만 빠진 직접 수행 요약을 찾는다. 임의의 뒷부분을 비교하지 않는다."""
    if UNCERTAIN.search(work) or NOT_MY_WORK.search(work):
        return None
    *before, last = project_clauses(work)
    if any(not re.fullmatch(rf"(?:{TECH.pattern})\s*(?:강의|수업)(?:를|을)?\s*수강", part, re.I)
           for part in before):
        return None
    stack = STACK_PREFIX.match(last)
    if stack:
        summary = _work_key(last[stack.end():])
        if not TECH.search(summary) and re.fullmatch(rf".+[을를] 직접 (?:{WORK.pattern})했다", summary):
            return summary
    return None


def _joined_work_keys(key):
    """'운영했고 … 수행했어'의 완료된 절만 '운영했다', '… 수행했다'로 비교한다."""
    parts = re.split(r"했(?:고|으며)\s+", key)
    if len(parts) < 2 or UNCERTAIN.search(key) or NOT_MY_WORK.search(key):
        return set()
    parts[:-1] = [part + "했다" for part in parts[:-1]]
    if not all(COMPLETED.search(part) for part in parts):
        return set()
    return {part for part in parts if TECH.search(part)}


def visible_projects(entries):
    """이전 대화에서는 저장본을 건드리지 않고 절 구분이 남은 문장을 한 번만 보여준다."""
    unique = {}
    previous = None
    for entry in entries:
        # 예전 저장 순서에서 바로 앞의 모델 요약이 명확할 때만 원문으로 대체한다.
        if previous and previous.endswith("했다."):
            summary = _short_work_key(entry)
            if unique.get(summary) == previous:
                del unique[summary]
        key = _work_key(entry)
        if (key not in unique or ("," in entry and "," not in unique[key])
                or (unique[key].endswith("했다.") and not entry.endswith("."))):
            unique[key] = entry
        previous = entry
    # 저장된 대화에는 추출 출처가 없다. 원문과 연달아 나온 동일한 기술·작업 절만 가린다.
    keys = list(unique)
    for i, key in enumerate(keys):
        parts = _joined_work_keys(key)
        for step in (-1, 1):
            j = i + step
            while 0 <= j < len(keys) and keys[j] in parts:
                unique.pop(keys[j], None)
                j += step
    return list(unique.values())


# 사용자가 직접 지목한 도구만 보완한다. 공고 검색의 필수 기술 필터와는 별개다.
SKILL_LIST = re.compile(
    r"(?:(?:저는|제가|나는|내가)\s*)?(?P<header>(?:보유\s*기술|기술\s*스택)\s*[은는이:：]?\s*)?"
    rf"(?P<names>(?:{TECH.pattern})(?:\s*(?:과|와|및|,|·|&)\s*(?:{TECH.pattern}))*)", re.I)
DIRECT_USE = re.compile(
    r"\s*(?:데이터\s*베이스|DB)?\s*[을를]?\s*(?:\d+(?:\.\d+)?\s*(?:년|개월)\s*(?:간|동안)?\s*)?"
    r"(?:직접\s*)?(?:(?:운영|사용|활용)(?:했(?:어요?|습니다|다|음|고|으며)|하고\s*있어요?)|쓰고|써요?|씁니다)"
    r"(?=$|[\s,])", re.I)
CLOUD_CONTEXT = re.compile(r"(?<![a-z0-9])(AWS|Azure|GCP)\s+(RDS|클라우드|환경)에서\s+", re.I)


def _recover_skills(changes, message):
    """발화에 나온 순서대로 보유·사용 기술을 합쳐 도구가 일부를 빠뜨려도 검색어를 유지한다."""
    confirmed = {}
    for sentence in SENTENCE.split(message):
        sentence = sentence.strip()
        match = SKILL_LIST.match(sentence)
        if not match or UNCERTAIN.search(sentence) or NOT_MY_WORK.search(sentence):
            continue
        tail = sentence[match.end():]
        declared = match["header"] and re.match(r"\s*(?:$|,|(?:이고|입니다|이야|이에요|예요)(?=$|[\s,]))", tail)
        if declared or DIRECT_USE.match(tail):
            for name in TECH.findall(match["names"]):
                confirmed.setdefault(skill_key(name), name)

    # 'AWS RDS에서 백업'은 수행 이력에 남긴다. 환경으로만 언급한 클라우드는 별도 가산하지 않는다.
    environment = set()
    for platform, service in CLOUD_CONTEXT.findall(message.casefold()):
        if message.casefold().count(platform) == 1:
            environment.update((platform, f"{platform} {service}"))
    if not confirmed and not environment:
        return
    for name in changes.get("skills", []):
        key = skill_key(name)
        if key not in environment:
            confirmed.setdefault(key, name)
    if confirmed:
        changes["skills"] = list(confirmed.values())
    else:
        changes.pop("skills", None)


def recover_profile(changes, message):
    """도구가 빠뜨린 자기소개와 수행 근거를 이번 발화에서만 보완한다."""
    for sentence in SENTENCE.split(message):
        years = CAREER_INTRO.search(sentence)
        if years and not re.search(r"공고|요건|조건|채용|친구|동료|팀원|타인|예시|가정|프로젝트", sentence[:years.start()]):
            if float(years[1]) > 0:
                changes.update(career="경력", experience_years=float(years[1]))
    # 개별 프로젝트나 교육 기간을 총경력으로 환산해 신입 전형을 덮어쓰지 않는다.
    if (not re.search(r"경력|연차|년\s*차", message)
            and re.search(r"(?:\d+\s*(?:년|개월|달)|(?:한|두|세|네)\s*달)"
                          r"\s*(?:간|동안|운영|개발|담당|구축|수행|실습|수강|교육|부트캠프|프로젝트)", message)):
        changes.pop("experience_years", None)
        if changes.get("career") == "경력":
            changes.pop("career")
    if changes.get("experience_years", 0) > 0:
        changes.setdefault("career", "경력")
    _recover_skills(changes, message)
    recover_work(changes, message)


def recover_work(changes, message):
    """도구가 기술명만 남겼을 때 취득한 자격증과 본인이 마친 작업의 원문을 보완한다."""
    originals, covered = [], set()
    sentences = [s.strip() for s in SENTENCE.split(message) if s.strip()]
    for part in sentences:
        # '자격증 취득했고 인턴 … 업무도 했어'를 하나의 인턴 결과물로 해석하지 않는다.
        earned = ACQUIRED.match(part)
        if earned and not (UNCERTAIN.search(part) or NOT_MY_WORK.search(part)):
            certs = changes.setdefault("certificates", [])
            name = earned["cert"]
            if not any(skill_key(c) == skill_key(name) for c in certs):
                certs.append(name)
            part = part[earned.end():].lstrip(" ,")
        actions = list(COMPLETED.finditer(part))
        if not actions or actions[-1].end() > 160:
            continue
        # 쉼표로 연결한 작업은 함께 두고, 뒤에 붙인 검색·저장 요청만 제외한다.
        end = actions[-1].end()
        tail = part[end:].strip(" ,")
        if tail and not (re.search(r"찾아|추천|보여|소개|저장|기록|등록", tail) or requests_analysis(tail)):
            continue
        work = part[:end]
        if UNCERTAIN.search(work) or NOT_MY_WORK.search(work):
            continue
        # 모델이 추출한 문장과 그 일부보다 사용자 원문을 우선해 수행·수강 절을 보존한다.
        key = _work_key(work)
        covered.update((key, _short_work_key(work)))
        covered.update(_joined_work_keys(key))
        covered.update(m[0].casefold() for m in TECH.finditer(work))
        covered.update(_work_key(part) for part in project_clauses(work))
        originals.append(work)
    if originals:
        # 경험 전체가 원문으로 복구됐으면 수강과 개발을 섞은 모델 요약을 중복 채점하지 않는다.
        if (originals == sentences[:-1] and requests_analysis(sentences[-1])
                and re.match(r"^(?:직무\s*)?(?:적합도|재분석|다시\s*분석)", sentences[-1])):
            changes["projects"] = originals
            return
        projects = [p for p in changes.get("projects", []) if _work_key(p) not in covered]
        # 한 발화의 원문 전체가 같은 순서로 복구된 경우만 묶음 요약을 제외한다.
        if len(originals) > 1 and projects:
            report = _report_key(originals)
            projects = [p for p in projects if _report_key(SENTENCE.split(p)) != report]
        changes["projects"] = [*projects, *originals]


def has_fit_evidence(profile):
    """근무 조건과 전공은 검색에만 사용한다. 적합도에는 본인이 입력한 역량 근거가 필요하다."""
    return any(isinstance(value, str) and value.strip()
               for field in ("skills", "certificates", "projects")
               for value in profile.get(field) or [])


def _is_required(message, value):
    """다른 조건의 '만'이 이 항목까지 필수로 만드는 것을 막는다."""
    word = re.escape(value)
    return bool(re.search(
        rf"(?:무조건|반드시|꼭|오직)\s*{word}|"
        rf"{word}\s*(?:에서|으로|로|에|근무|지역)?만(?!큼)|"
        rf"{word}(?:은|는|이|가)?\s*(?:근무\s*)?(?:필수|한정|외에는\s*불가)",
        message,
    ))


def remember(profile, changes, message):
    """기술 등은 누적하고, 사용자가 고친 단일 조건은 최신 값으로 교체한다."""
    for key in ("career", "experience_years", "major"):
        if key in changes:
            profile[key] = changes[key]

    for key in ("skills", "certificates", "projects"):
        if key in changes:
            values = list(profile.get(key, []))
            identity = _work_key if key == "projects" else str.casefold
            known = {identity(s) for s in values}
            for value in changes[key]:
                normalized = identity(value)
                if value and normalized not in known:
                    values.append(value)
                    known.add(normalized)
            profile[key] = values

    # v3의 preferences는 선호순 배열이다. 필수 조건으로 승격한 값은 중복 저장하지 않는다.
    required = dict(profile.get("required_filters") or {})
    preferred = dict(profile.get("preferences") or {})
    conditions = {**changes.get("preferences", {}), **changes.get("required_filters", {})}
    for key, value in conditions.items():
        if key != "role" and _is_required(message, value):
            required[key] = value
            preferred.pop(key, None)
        else:
            preferred[key] = [value]
            required.pop(key, None)
    if required or "required_filters" in profile:
        profile["required_filters"] = required
    if preferred or "preferences" in profile:
        profile["preferences"] = preferred


def search_profile(profile):
    """검색어에 반영된 기술·자격증과 프로젝트 원문은 조회 함수에 다시 전달하지 않는다."""
    return {key: profile[key] for key in ("career", "experience_years") if profile.get(key) is not None}


def personalized_search(args, profile, changes=None, *, interest=None):
    """기존 v3 검색 함수에 넘길 필터와 임베딩 검색어를 만든다."""
    filters = dict(profile.get("required_filters") or {})
    track = conditions(profile=profile)["track"]
    if track:
        filters["career"] = track
    # 이번 검색에만 지정한 조건은 저장된 조건보다 우선한다.
    current = dict(args.get("filters") or {})
    preferences = profile.get("preferences") or {}
    if changes:
        # 직무와 전형은 이번 요청을 우선한다. 특히 신입 전형을 빼면 이전 경력 정보가 적용된다.
        for key in (changes.get("preferences", {}) | changes.get("required_filters", {})):
            if key not in ("role", "career") and key in current and current[key] in preferences.get(key, []):
                current.pop(key)
    # 희망 직무 질문에 명시한 이번 지역은 프로필의 선호 지역과 중복되어도 유지한다.
    filters.update(interest or {})
    filters.update(current)
    filters = LookupFilters.model_validate(filters).model_dump(exclude_none=True)

    if args.get("certificates") or args.get("skills") or args.get("requirement_type"):
        # 공고에 명시된 요건 검색에는 프로필을 임베딩 검색어로 추가하지 않는다.
        return dict(args, filters=filters)
    # 직무는 임베딩과 후보 정렬에 쓴다. 기술을 합치기 전에 직무명을 분리해 둔다.
    role = requested_role(filters.get("role"), args.get("query"))
    if not role and not args.get("query") and preferences.get("role"):
        role = requested_role(" / ".join(preferences["role"]))
    if role:
        filters["role"] = role
    terms = []
    for key, choices in preferences.items():
        if key not in filters and isinstance(choices, list):
            terms.extend(choices)
    terms.extend(profile.get("skills", []))
    terms.extend(profile.get("certificates", []))
    if profile.get("major"):
        terms.append(profile["major"])

    # 직무는 filters에 두고, 화면과 실제 임베딩 요청에서 같은 방식으로 합친다.
    return dict(args, query=embedding_query(None, args.get("query"), terms), filters=filters)


def describe_search(args, profile=None):
    filters = args.get("filters", {})
    required = [str(value) for key, value in filters.items() if key not in ("role", "career", "experience_years")]
    scope = conditions(filters, profile)
    if scope["track"]:
        years = f" {scope['years']:g}년" if scope["years"] is not None else ""
        required.append(scope["track"] + years)
    required.extend(args.get("certificates", []))
    required.extend(args.get("skills", []))
    if args.get("requirement_type"):
        required.append("우대" if args["requirement_type"] == "preferred" else "필수")
    terms = embedding_query(filters.get("role"), args.get("query"))
    lines = []
    if required:
        lines.append("필수 조건: " + ", ".join(required))
    if terms:
        lines.append("관련 공고를 찾을 검색어: " + terms)
    return "\n".join(lines)
