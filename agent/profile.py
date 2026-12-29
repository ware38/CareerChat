"""같은 대화에서 화면이 넘겨주는 profile 딕셔너리만 사용한다."""
import re

from agent.tools import LookupFilters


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
            known = {s.casefold() for s in values}
            for value in changes[key]:
                if value and value.casefold() not in known:
                    values.append(value)
                    known.add(value.casefold())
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


def personalized_search(args, profile, changes=None):
    """기존 v3 검색 함수에 넘길 필터와 임베딩 검색어를 만든다."""
    filters = dict(profile.get("required_filters") or {})
    if profile.get("career") in ("신입", "경력"):
        filters["career"] = profile["career"]
    # 이번 검색에만 지정한 조건은 저장된 조건보다 우선한다.
    current = dict(args.get("filters") or {})
    preferences = profile.get("preferences") or {}
    if changes:
        # 한 문장에서 모델이 같은 희망 조건을 조회 필터로도 보낼 수 있다.
        for key in (changes.get("preferences", {}) | changes.get("required_filters", {})):
            if key in current and current[key] in preferences.get(key, []):
                current.pop(key)
    filters.update(current)
    filters = LookupFilters.model_validate(filters).model_dump(exclude_none=True)

    if args.get("certificates") or args.get("skills") or args.get("requirement_type"):
        # 공고에 명시된 요건 검색에는 프로필을 임베딩 검색어로 추가하지 않는다.
        return dict(args, filters=filters)
    terms = [args.get("query", "")]
    for key, choices in preferences.items():
        if key not in filters and isinstance(choices, list):
            terms.extend(choices)
    terms.extend(profile.get("skills", []))
    terms.extend(profile.get("certificates", []))
    if profile.get("major"):
        terms.append(profile["major"])

    # 사용자가 붙여 넣은 프로젝트 원문이나 프로필 전체를 임베딩에 보내지 않는다.
    words = []
    seen = {w.casefold() for w in filters.get("role", "").split()}
    for term in terms:
        for word in term.split():
            if word.casefold() not in seen:
                seen.add(word.casefold())
                words.append(word)
    return dict(args, query=" ".join(words), filters=filters)


def describe_search(args):
    filters = args.get("filters", {})
    required = [str(value) for key, value in filters.items() if key != "role"]
    required.extend(args.get("certificates", []))
    required.extend(args.get("skills", []))
    if args.get("requirement_type"):
        required.append("우대" if args["requirement_type"] == "preferred" else "필수")
    terms = " ".join(filter(None, [filters.get("role"), args.get("query")]))
    lines = []
    if required:
        lines.append("필수 조건: " + ", ".join(required))
    if terms:
        lines.append("관련 공고를 찾을 검색어: " + terms)
    return "\n".join(lines)
