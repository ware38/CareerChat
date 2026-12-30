"""대화별 검색 조건과 결과 ID만 보관한다. 모델에는 ID를 전달하지 않는다."""
import re

from agent.tools import LookupFilters, Search, Summary
from rag.occupations import ROLE_LABELS, SPECIALTIES
from rag.profile import CERTIFICATE, TECH, skill_key
from rag.regions import AREA, region_text

FILTERS = set(LookupFilters.model_fields)
FIELDS = {"filters", "query", "top_k", "skills", "certificates", "requirement_type", "use_profile"}
ROLE_NAMES = [v for k, v in ROLE_LABELS.items() if k != "unclassified"] + list(SPECIALTIES)
ROLE_NAMES += ["DB 엔지니어", "서버 개발자", "데이터 분석가", "백엔드 개발자", "프론트엔드 개발자"]
ROLE_WORD = re.compile(r"(?<![가-힣a-z0-9])(" + "|".join(
    re.escape(name).replace(r"\ ", r"\s*") for name in sorted(ROLE_NAMES, key=len, reverse=True)
) + r")(?![a-z0-9])", re.I)


def interest_scope(message):
    """희망 직무 질문에 '서울에서 데이터 분석을 하고 싶어'처럼 답한 경우만 보완한다."""
    text = region_text(message)
    areas = list(AREA.finditer(text))
    if len(areas) != 1 or re.search("무관|제외|말고|아닌|아니라|빼고|싫|않", text):
        return {}
    area = areas[0]
    role = ROLE_WORD.search(text, area.end())
    if (not role or not re.fullmatch(r"에서(?:만)?\s*", text[area.end():role.start()])
            or not re.match(r"[을를]\s*하고\s*싶(?:어|다|습니다)", text[role.end():])):
        return {}
    return {"location": area[1], "role": role[1]}


def _require_term(args, changes, message, field, token):
    """공고에 요구한 단어 한 번을 사용자 이력으로도 저장하지 않는다."""
    key = skill_key(token)
    terms = args.setdefault(field, [])
    if key not in {skill_key(t) for t in terms}:
        if len(terms) >= 10:
            return
        terms.append(token)
    if skill_key(args.get("query", "")) == key:
        args["query"] = ""
    if message.casefold().count(token.casefold()) == 1:
        for name in ("certificates", "skills"):
            if name in changes:
                changes[name] = [v for v in changes[name] if skill_key(v) != key]


def _certificate_filters(args, changes, message):
    # '정보처리기사 우대'는 공고의 요건이다. 사용자 보유 사실은 따로 밝혀야 한다.
    for cert in CERTIFICATE.finditer(message):
        tail = message[cert.end():]
        kind = re.match(r"\s*(?:자격증)?(?:을|를|이|가)?\s*(?:있으면\s*)?(우대|필수)", tail)
        if not kind or NEGATIVE_REQUIREMENT.match(tail) or re.match(r"\s*말고", tail[kind.end():]):
            continue
        args["requirement_type"] = "preferred" if kind[1] == "우대" else "required"
        _require_term(args, changes, message, "certificates", cert.group())
        # 보유 기술을 모두 우대해야 하는 공고로 바뀌지 않도록 한다.
        owned = {skill_key(s) for s in changes.get("skills", [])}
        if args.get("skills"):
            args["skills"] = [s for s in args["skills"] if skill_key(s) not in owned | {skill_key(cert.group())}]
            if not args["skills"]:
                args.pop("skills")


def _skill_filters(args, changes, message):
    """‘SQL을 쓰는 공고’처럼 명확한 조건만 복원한다. 단순 관심사와 이력은 의미 검색에 남긴다."""
    clear = args.get("clear", [])
    if "skills" in clear or re.search(r"제외|빼고|말고|해제|풀어|아닌|아니|아님|대신|않는", message):
        return
    # skills는 AND 조건이므로 선택형 나열을 임의로 필수 조건으로 바꾸지 않는다.
    mentions = list(TECH.finditer(message))
    if any(message[a.end():b.start()].strip().casefold() in ("또는", "혹은", "이나", "나", "/", "or")
           for a, b in zip(mentions, mentions[1:])):
        return
    group = []
    end = 0
    for match in mentions:
        # 'SQL과 Python을 쓰는'은 두 기술 모두, 'SQL을 배웠고 Python을 쓰는'은 Python만.
        if message[end:match.start()].strip() not in ("과", "와", "및", ",", "·", "&"):
            group = []
        group.append(match.group())
        end = match.end()
        target = re.match(
            r"\s*[을를이가은는]?\s*(?:(필수|우대)|쓰는|다루는|"
            r"(?:사용|활용)(?:하는|(?=\s*(?:공고|직무|포지션|기업|회사)))|"
            r"(?:요구|명시|언급)(?:하는|한|된))",
            message[end:],
        )
        if not target or re.match(r"\s*(?:경험|사람|프로젝트|개발자(?:예요|입니다|야|인데))", message[end + target.end():]):
            continue
        if target[1] and "requirement_type" not in clear:
            args["requirement_type"] = "preferred" if target[1] == "우대" else "required"
        for token in group:
            _require_term(args, changes, message, "skills", token)


TRACK_INTRO = re.compile(
    r"^\s*(?:저는|나는|전|난)?\s*(신입|경력)(?:직)?(?:인데요?|이고|입니다|이에요|이야)[\s,.!?]*"
)
TRACK_APPLICATION = re.compile(r"(신입|경력)(?:직)?으로\s*지원(?:이?\s*가능|할\s*수\s*있|하고\s*싶|[.!?]*$)")
PROFILE_PREFIX = re.compile(r"^\s*(?:내|제)\s*(?:이력(?:서)?|프로필|스펙|역량|조건)에\s*맞는\s*")
KEEP_CONDITIONS = re.compile(r"조건[은을]?\s*(?:그대로\s*)?유지(?:하고(?!\s*싶)|하면서|해서|한\s*채)")
TECH_SCOPE = re.compile(rf"(?:{TECH.pattern})[을를]?\s*(?:쓰는|사용하는|활용하는)\s+", re.I)
NEGATIVE_REQUIREMENT = re.compile(
    r"^\s*(?:자격증)?[을를이가은는]?\s*(필수|우대)(?:사항|요건)?(?:인|하는)?\s*"
    r"(조건|공고|회사|포지션)?[을를이가은는만]?\s*(빼|제외|해제|풀어|아닌|아니|아님)"
)


def _negative_requirement(args, message, previous):
    """기존 조건을 해제하는 것과 특정 요건의 공고를 제외하는 것을 구별한다."""
    for field, pattern in (("certificates", CERTIFICATE), ("skills", TECH)):
        for token in pattern.finditer(message):
            negative = NEGATIVE_REQUIREMENT.match(message[token.end():])
            if not negative:
                continue
            if negative[2] != "조건" and negative[3] not in ("해제", "풀어"):
                return (f"‘{token.group()} {negative[1]}’ 공고만 제외하는 검색은 아직 지원하지 않아요. "
                        f"기존 조건만 지우려면 ‘{token.group()} {negative[1]} 조건 해제’라고 말씀해 주세요.")
            if (previous and [skill_key(t) for t in previous.get(field, [])] == [skill_key(token.group())]
                    and not pattern.search(message, token.end())):
                args["mode"] = "refine"
                clear = args.setdefault("clear", [])
                for key in (field, "requirement_type"):
                    args.pop(key, None)
                    if key not in clear:
                        clear.append(key)
            return None


def _apply_track(args, career, message):
    """이번 전형은 이전 검색보다 우선한다. 전형만으로 사용자 연수를 추정하지 않는다."""
    filters = args.setdefault("filters", {})
    filters["career"] = career
    if career == "신입":
        filters.pop("experience_years", None)
        update = args.get("profile_update", {})
        if update.get("experience_years") == 0 and not re.search(r"(?<!\d)0\s*년", message):
            update.pop("experience_years")


def _check_scope(args, message, *, job_search=False):
    if job_search:
        # '서울 말고 부산으로'에서 기존 지역을 다시 적용하지 않는다. 다중 지역과 상세 주소는 도구를 따른다.
        areas = list(AREA.finditer(message))
        if (len(areas) == 2 and re.fullmatch(r"[은는]?\s*(?:말고|대신)\s*", message[areas[0].end():areas[1].start()])
                and re.match(r"\s*(?:[.!?]|$|신입|경력|공고|채용|(?:으?로|에서)\s*(?:바꿔|변경|찾아|검색|추천|보여))",
                             message[areas[1].end():])):
            args.setdefault("filters", {})["location"] = areas[1][1]
            args.pop("add_locations", None)
            message = message[areas[1].start():]
        switch = re.search(r"(경력|신입)직?\s*(?:말고|대신)\s*(경력|신입)직?\s*(?:(\d{1,2})\s*년)?"
                           r"(?=\s*(?:으?로\s*(?:바꿔|변경)|공고|채용|[.!?]|$))", message)
        if switch and switch[1] != switch[2]:
            _apply_track(args, switch[2], message)
            if switch[2] == "경력" and switch[3]:
                args["filters"]["experience_years"] = float(switch[3])
        # "경력직 말고 신입으로 지원"처럼 전형을 바꿀 때만 앞의 제외 조건을 걷어 낸다.
        message = re.sub(r"(?<![가-힣])(?:경력직?\s*말고\s*(?=신입)|신입직?\s*말고\s*(?=경력))", "", message)
    if re.search("제외|빼고|말고|해제|풀어|아닌|아니|대신", message):
        return
    # 자기소개를 떼고 "서울경기권 백엔드 개발자 공고"의 지역과 직무를 복원한다.
    intro = TRACK_INTRO.match(message) if job_search else None
    text = region_text(message[intro.end():] if intro else message)
    if job_search:
        # '내 이력에 맞는'과 '조건은 유지하고'를 빼면 지역·전형·직무가 공고 앞에 남는다.
        text = KEEP_CONDITIONS.sub(" ", PROFILE_PREFIX.sub("", text), count=1)
        # '서울에서 SQL을 쓰는 신입 공고'의 지역과 전형을 복원할 때만 중간 기술 문구를 걷어 낸다.
        text = TECH_SCOPE.sub("", text)
    roles = list(ROLE_WORD.finditer(text))
    clear = args.get("clear", [])
    intern = re.search(
        r"(채용\s*연계형?|일반)?\s*인턴(?:십)?\s*"
        r"(?:만\s*(?=$|[.!?]|보여|찾아|추천|검색|남겨|골라)|(?:채용\s*)?공고|포지션)", text)
    if (intern and "employment_type" not in clear
            and not re.search(r"정규직|계약직|체험형|전환형|또는|혹은", text)):
        kind = {None: "인턴", "일반": "일반 인턴"}.get(intern[1], "채용연계형 인턴")
        args.setdefault("filters", {})["employment_type"] = kind
        text = re.sub(r"(?:채용\s*연계형?|일반)?\s*인턴(?:십)?\s*(?=(?:채용\s*)?공고)", " ", text)
    if (len(roles) == 1 and "role" not in clear and args.get("skill") != roles[0][1]
            and re.match(r"\s*(?:(?:신입|경력)직?\s*)?(?:채용\s*)?공고", text[roles[0].end():])):
        role = roles[0][1]
        if role != args.get("query"):
            args.setdefault("filters", {}).setdefault("role", role)
        text = text.replace(role, "", 1)
    areas = list(AREA.finditer(text))
    if (len(areas) == 1 and areas[0].start() == 0 and not args.get("add_locations") and "location" not in clear
            and re.match(r"(?:에서)?\s*(?:신입|경력|채용)?\s*공고", text[areas[0].end():])):
        args.setdefault("filters", {}).setdefault("location", areas[0][1])

    if ("career" in clear or len(set(re.findall("신입|경력", message))) != 1
            or re.search(r"(?:신입|경력)(?:직)?\s*무관", message)):
        return
    track = re.search(r"(신입|경력)(?:직)?\s*(?:채용\s*)?공고", text if job_search else message)
    if job_search:
        track = track or intro or TRACK_APPLICATION.search(text)
        if track:
            _apply_track(args, track[1], message)
    elif track and "experience_years" not in args.get("filters", {}):
        # 통계는 공고에 직접 붙인 전형만 보완한다. 자기소개로 전체 표본을 좁히지 않는다.
        args.setdefault("filters", {}).setdefault("career", track[1])


def statistics_followup(message, previous):
    """직전 표의 형식이나 필수·우대 구분만 바꿀 때 집계 대상과 분모를 유지한다."""
    if not isinstance(previous, dict) or not previous:
        return None
    try:
        # 브라우저에서 복원한 조건도 현재 도구의 규격으로 검증한다.
        scope = Summary.model_validate({"group_by": "all", **previous}).model_dump(exclude_none=True)
    except ValueError:
        return None

    compact = "".join(message.split()).casefold().rstrip(".!?~")
    if re.fullmatch(r"(?:그럼|그걸|이걸|(?:방금|직전|이전)?(?:통계|결과)[을를]?)?"
                    r"표로도?(?:다시)?(?:보여|정리해|만들어)?(?:줘|주세요)?요?", compact):
        return scope

    # 새 기술·지역·직무가 있거나 공고 목록을 요청하면 기존 도구 선택을 따른다.
    if not scope.get("skill"):
        return None
    skill = re.escape("".join(scope["skill"].split()).casefold())
    match = re.fullmatch(
        rf"(?:그중(?:에서?)?(?:은|는)?|그럼)(?:{skill}[을를이가]?)?"
        r"(우대|필수)(?:사항|요건|조건)?(?:하는|인|로요구하는|인경우)?(?:공고|포지션|곳|건)?만?[은는]?"
        r"(?:몇(?:개|건)(?:이?야|인가요|예요|이에요)?|(?:비율|건수|개수)[은는가]?(?:얼마야|알려줘)?)",
        compact)
    if not match:
        return None
    scope["requirement_type"] = "preferred" if match[1] == "우대" else "required"
    if scope["group_by"] == "all":
        # 단일 숫자를 물으면 표 전용 인자 없이 건수와 비율을 답한다.
        return {key: scope[key] for key in ("skill", "filters", "requirement_type") if key in scope}
    return scope


def check_statistics_request(args, message, previous=None):
    """후속 통계는 직전 조건을 복원하고, 새 통계는 명시된 모집 범위만 보완한다."""
    restored = statistics_followup(message, previous)
    if restored is not None:
        args.clear()
        args.update(restored)
    else:
        # '서울 신입 공고에서 SQL은 몇 개야?'는 공고 목록이 아니라 별도 모집단의 수를 묻는다.
        # 지역·전형과 기술 한 가지로 한정해 직전 검색 직무나 이력 조건이 섞이지 않게 한다.
        text = region_text(message.strip())
        area = AREA.match(text)
        rest = text[area.end():].removeprefix("에서").strip() if area else text
        count = re.fullmatch(
            r"(?:(신입|경력)직?\s*)?(?:채용\s*)?공고(?:에서|에|중)\s*(.+?)[은는이가]?\s*"
            r"몇\s*(?:개|건)(?:이?야|인가요|이에요|예요)?[.?!~]*", rest)
        if count:
            skill = count[2].strip()
            if TECH.fullmatch(skill) or CERTIFICATE.fullmatch(skill):
                args.clear()
                args["skill"] = skill
                if area:
                    args["filters"] = {"location": area[1]}
                if count[1]:
                    args.setdefault("filters", {})["career"] = count[1]
                return
    if not args:
        return

    filters = args.get("filters", {})
    role = "".join(filters.get("role", "").split()).casefold()
    if role and role == "".join(args.get("skill", "").split()).casefold() and CERTIFICATE.fullmatch(role):
        # 자격증을 직무명으로도 전달하면 실제 요건 집계 전에 표본이 사라진다.
        filters.pop("role")
        if not filters:
            args.pop("filters")

    if restored is not None:
        return
    compact = "".join(message.split())
    _check_scope(args, message)
    if re.search("무관|제외|빼고|말고|해제|풀어|아닌|대기업|중견기업|중소기업|사기업|민간", compact):
        return
    if (re.search(r"(?:공공기관|공기업)의?전산직", compact)
            and not re.search(r"전산직(?:과|및|또는|이나|[·/,])", compact)
            and args.get("skill") != "전산직"):
        filters = args.setdefault("filters", {})
        filters.setdefault("company_size", "국내 공공기관·공기업")
        filters.setdefault("role", "전산직")


def check_search_request(args, message, previous=None):
    """도구가 놓치거나 프로필과 뒤바꾼 명시적 공고 조건만 원문과 대조한다."""
    hint = _negative_requirement(args, message, previous)
    if hint:
        return hint
    if previous and KEEP_CONDITIONS.search(message):
        # 조건 유지는 직전 결과 수로 후보를 제한하라는 뜻이 아니다.
        if not re.search(r"그\s*중|중에서|\s중\b|목록|결과|안에서|내에서|추천해?\s*준|추천한", message):
            args["mode"] = "refine"
        if re.search(r"일반\s*(?:검색|추천|조회)|(?:프로필|이력(?:서)?|맞춤)[은는을를]?\s*(?:제외|빼고|말고|없이)", message):
            args["use_profile"] = False
        elif (previous.get("use_profile") and "추천" in message
              and not re.search(r"무관|상관없이|하지\s*마|제외|빼고|말고|없이", message)):
            args["use_profile"] = True
    count = re.search(r"(?:공고|포지션|일자리|기업|회사|상위)(?:를|을)?\s*(\d{1,2})\s*(?:건|개(?!월)|곳)", message)
    if count and 1 <= int(count[1]) <= 20:
        args["top_k"] = int(count[1])

    _check_scope(args, message, job_search=True)
    changes = args.get("profile_update", {})
    # '경력 2년 공고'의 숫자가 빠지면 해당 연차로 지원할 수 없는 공고까지 섞인다.
    # 연수 범위·전형 전환·개별 프로젝트 기간은 사용자 경력으로 추정하지 않는다.
    years = re.search(r"경력\s*(\d{1,2}(?:\.\d+)?)\s*년(?=\s*(?:공고|채용|포지션|인\s*(?:나|내|저|제)|$))", message)
    if (years and len(re.findall(r"\d+\s*년", message)) == 1
            and not re.search(r"신입|무관|제외|말고|해제|풀어|아닌", message)
            and not {"career", "experience_years"}.intersection(args.get("clear", []))
            and "experience_years" not in changes and "experience_years" not in args.get("filters", {})):
        args.setdefault("filters", {}).update(career="경력", experience_years=float(years[1]))
    _certificate_filters(args, changes, message)
    _skill_filters(args, changes, message)
    if changes.get("certificates") and not re.search(r"우대|필수|명시|요구|조건|가점", message):
        args.pop("requirement_type", None)
    changes = {k: v for k, v in changes.items() if v != []}
    if changes:
        args["profile_update"] = changes
    else:
        args.pop("profile_update", None)


def previous_search(profile):
    state = profile.get("_search")
    if not isinstance(state, dict):
        return {}, []
    try:
        saved = Search.model_validate(state["args"]).model_dump(exclude_none=True, include=FIELDS)
        ids = state["ids"]
        if not isinstance(ids, list) or len(ids) > 20 or any(type(i) is not int for i in ids):
            return {}, []
        return saved, ids
    except (ValueError, KeyError, TypeError):
        return {}, []


def merge_search(args, previous, ids):
    """다시 지정한 필드만 교체하고 해제 요청과 지역 추가를 따로 처리한다."""
    changes = dict(args)
    mode = changes.pop("mode")
    clear = changes.pop("clear", [])
    extra = changes.pop("add_locations", [])
    if mode != "new" and not previous:
        return None
    merged = dict(previous) if mode != "new" else {}
    filters = dict(merged.pop("filters", {}))
    for key in clear:
        (filters if key in FILTERS else merged).pop(key, None)
    update = dict(changes.pop("filters", {}))
    if "career" in clear or update.get("career") == "신입":
        filters.pop("experience_years", None)
    if "experience_years" in update and filters.get("career") == "신입":
        filters["career"] = "경력"
    if extra:
        locations = [filters.get("location"), update.get("location"), *extra]
        update["location"] = ", ".join(dict.fromkeys(v for v in locations if v))
    filters.update(update)
    merged.update(changes)
    # 검색어를 해제해도 지역·요건만으로 조회할 때 빈 문자열이 필요하다.
    merged.setdefault("query", "")
    if filters:
        merged["filters"] = filters
    if mode == "within_results":
        if not ids:
            return None
        merged["within_ids"] = ids
    return merged


def search_snapshot(args, rows):
    return {"args": {k: v for k, v in args.items() if k in FIELDS},
            "ids": [row["posting_job_id"] for row in rows]}
