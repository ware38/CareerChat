"""입문 상담. 선택한 공고 한 건을 기준으로 질문하고 v3 분석 결과를 로드맵에 넘긴다."""
import re

from agent.analysis import ASK_CAREER, analyze_skills, make_reply
from agent.conditions import split_personal_condition
from agent.profile import describe_search, personalized_search, requests_analysis, search_profile


GOAL = "바로 지원할 공고를 찾을까요, 아니면 공부할 직무부터 골라 볼까요? ‘지원’ 또는 ‘공부’로 답해 주세요."
INTEREST = "관심 있는 업무나 원하는 근무 지역이 있나요? 아직 모르겠다면 ‘아무거나’라고 해도 돼요."
STUDY = re.compile(
    r"공부(?:부터|하고싶|해보고싶|를?시작|할직무|하려|할래|해야|방법)|무슨공부|뭘공부|"
    r"뭐부터공부|배우고싶|배워보고싶|배울직무|학습계획|입문하고싶|직무탐색|처음부터시작|뭐부터시작"
)
BEGINNER = re.compile(r"(?:준비|해본|스펙|경험|기술|자격증).{0,10}없|아무것도몰라|아직못정|직무를?모르겠")


def clean_study_terms(args):
    """학습 의사를 직무·기술로 잘못 뽑아도 검색이나 다음 추천에 남지 않게 한다."""
    def clean(text):
        return " ".join(word for word in text.split()
                        if not re.fullmatch(r"공부(?:부터|하고|를|할|하기)?", word))

    args["query"] = clean(args["query"])
    changes = args.get("profile_update", {})
    for group in (args.get("filters"), changes.get("preferences"), changes.get("required_filters")):
        if group and "role" in group:
            role = clean(group.pop("role"))
            if role:
                group["role"] = role
    if "skills" in changes:
        changes["skills"] = [skill for skill in changes["skills"] if clean(skill)]


def ask_goal(profile):
    profile["_learning"] = {"stage": "goal"}
    return make_reply("ok", GOAL)


def only_conditions(profile):
    prefs = profile.get("preferences") or {}
    conditions = profile.get("required_filters") or any(prefs.values()) or profile.get("career")
    return bool(conditions) and not any((
        prefs.get("role"), profile.get("skills"), profile.get("certificates"),
        profile.get("projects"), profile.get("major"),
    ))


def wants_study(text, profile):
    stage = profile.get("_learning", {}).get("stage")
    if re.search("통계|비율|바로지원|지원할공고|공부하고싶지않", text):
        return False
    return (stage == "criteria" or bool(STUDY.search(text)) or
            (stage == "goal" and ("공부" in text or "배우" in text)))


def wants_goal(text, profile, wish):
    if wish and only_conditions(profile):
        return True
    # 같은 메시지에 근무 조건이 있으면 LLM이 먼저 값을 추출해야 한다.
    return bool(BEGINNER.search(text) and not re.search(
        r"공고|통계|지원|추천|근무|지역|정규직|인턴|계약직|에서만|근처|신입|경력|자격증일정", text,
    ))


def ask_condition(profile):
    profile.pop("_asking_interest", None)
    profile["_learning"] = {"stage": "criteria"}
    return make_reply("ok", INTEREST)


def explore(profile, args):
    """검색 순서를 유지하면서 서로 다른 직무를 최대 세 건까지 보여 준다."""
    from rag.jobs import search_jobs

    profile.pop("_asking_interest", None)
    hits = search_jobs(**dict(args, top_k=20), profile=search_profile(profile))
    options = []
    seen = set()
    for row in hits:
        role = "".join(row["role"].split()).casefold()
        if not role or role in seen:
            continue
        seen.add(role)
        options.append(row)
        if len(options) == 3:
            break

    if not options:
        profile["_learning"] = {"stage": "criteria"}
        return make_reply("no_data", describe_search(args, profile) +
                          "\n일치하는 공고가 없어요. 어떤 조건을 바꿔서 다시 찾아볼까요?")

    profile["_learning"] = {"stage": "choose", "options": options}
    lines = ["공부할 직무를 고르기 위해 공고에서 어떤 역량을 요구하는지 비교해 볼게요.", describe_search(args, profile)]
    for i, row in enumerate(options, 1):
        excerpt = " ".join((row["excerpt"] or "").split())
        lines.append(f"{i}. {row['role']} · {row['company']} — {excerpt[:150] or '원문 확인 필요'}")
    lines.append("어떤 직무부터 살펴볼까요? 예: 1번 공고. 상담을 마치려면 ‘상담 종료’라고 적어 주세요.")
    return make_reply("ok", "\n\n".join(filter(None, lines)), options)


def public_profile(profile):
    return {k: v for k, v in profile.items() if not k.startswith("_")}


def career_reply(message):
    """전형을 되물은 직후의 짧은 답만 받는다. '신입 공고 찾아줘'는 새 요청이다."""
    track = re.fullmatch(r"(신입|경력)(?:직)?(?:전형)?(?:으로요?|이야|입니다|이요|이에요|요)?[.!]?",
                         "".join(message.split()))
    return track[1] if track else None


def end_questions(profile, job_id):
    """다른 기능으로 넘어갈 때 선택한 포지션에서 이미 확인한 답변은 유지한다."""
    state = profile.get("_learning")
    if state and job_id is not None and state.get("job_id") == job_id:
        state["stage"] = "done"
        state.pop("question", None)
    else:
        profile.pop("_learning", None)


def _choose(message, options):
    number = re.fullmatch(r"(\d{1,2})\s*(?:번|번째)?(?:\s*공고)?[.!]?", message)
    if number and 1 <= int(number[1]) <= len(options):
        return options[int(number[1]) - 1]["posting_job_id"]
    for row in options:
        if message.casefold() == row["role"].casefold():
            return row["posting_job_id"]
    return None


def _question(check):
    label = "필수" if check["kind"] == "required" else "우대"
    return (f"{label} 요건 ‘{check['name']}’에 대해 확인할게요.\n"
            f"공고 근거: “{check['evidence']}”\n\n"
            "이 조건을 충족하시나요? ‘네’, ‘아니요’, ‘모르겠어요’ 중 하나로 답해 주세요. "
            "나머지는 ‘나머지 건너뛰기’로 남겨 둘 수 있어요.")


def _answer(message, check):
    """현재 질문에 대한 분명한 답만 판정한다. 모호한 답은 재질문한다."""
    text = "".join(message.split()).rstrip(" .!?~")
    name = "".join(check["name"].split())
    if name and text.casefold().startswith(name.casefold()):
        text = re.sub(r"^(?:은|는|이|가|을|를)", "", text[len(name):])
    if re.fullmatch(r"네|예|응|맞아|가능해요?|할줄알아(?:요)?|해봤어(?:요)?|있어(?:요)?|충족", text):
        return "met"
    if re.fullmatch(r"아니(?:요|오|야)?|미충족|(?:아직|한번도)?(?:못해|할줄몰라|안해봤어|없어|해본적이?없어)요?", text):
        return "unmet"
    if re.fullmatch(r"(?:잘)?모르겠(?:어|어요|습니다)|건너뛰기|패스|확인필요", text):
        return "unknown"
    return None


def _finish(analysis, profile, hours):
    from agent.roadmap import build_roadmap

    plan = build_roadmap(analysis, public_profile(profile))
    if plan["status"] != "ok":
        return dict(analysis, status=plan["status"], answer=plan["answer"])
    first = next((s for s in plan["steps"] if s["action"] == "보완"), None)
    answer = plan["answer"]
    if first:
        start = f"주 {hours}시간 중 첫 30분" if hours else "첫 30분"
        task = "입문 예제 하나를 따라 하고, 입력값을 바꿔 결과가 어떻게 달라지는지 기록해 보세요."
        if first["name"].casefold() in ("sql", "sql 활용", "sql 활용 능력"):
            task = "작은 채용공고 표에서 SELECT와 WHERE로 서울 공고만 조회하고 원문과 비교해 보세요."
        practice = ""
        if hours:
            sessions = min(5, hours)
            practice = f"\n이번 주에는 {sessions}회로 나누어 한 번에 {hours * 60 // sessions}분씩 연습해 보세요."
        answer = f"{start} · {first['name']}\n{task}{practice}\n\n{answer}"
    return dict(analysis, answer=answer, plan=plan)


def _advance(profile):
    """항상 선택한 직무를 다시 읽고, 아직 묻지 않은 필수 요건부터 확인한다."""
    state = profile["_learning"]
    reply = analyze_skills(state["job_id"], profile, include_fit=True)
    fit = reply.pop("fit", None)
    if reply["status"] != "ok":
        if reply["status"] == "no_data":
            profile.pop("_learning")
        return reply

    if not reply["checks"]:
        if reply["answer"] == ASK_CAREER:
            state["stage"] = "career"
        else:
            state["stage"] = "done"
        return reply

    # 이미 수행한 작업은 다시 묻지 않는다. 혼합 조건과 기간은 원문대로 확인한다.
    units = fit["items"]
    done = {u["check_index"] for u in units}
    done.difference_update(u["check_index"] for u in units
                           if u["score"] < 100 or u["review"] or u["duration"])
    # 원문 전체에 네/아니요로 답하므로 개인 자격이 섞인 문구도 채팅으로 묻지 않는다.
    remaining = []
    has_notice = False
    needs_practice = False
    for i, check in enumerate(reply["checks"]):
        work, notice = split_personal_condition(check)
        if notice and check["result"] != "met":
            has_notice = True
        if work and check["result"] == "unmet":
            needs_practice = True
        if not notice and i not in done:
            remaining.append(check)
    if not state.get("skip_rest"):
        for check in sorted(remaining, key=lambda c: c["kind"] != "required"):
            if check["result"] == "unknown" and check not in state["answers"]:
                state.update(stage="check", question=check)
                reply["answer"] = _question(check)
                return reply

    if needs_practice:
        if "hours" not in state:
            state["stage"] = "hours"
            reply["answer"] = "일주일에 몇 시간 공부할 수 있나요? 예: 주 3시간. 아직 모르면 ‘건너뛰기’라고 해 주세요."
            return reply
        reply = _finish(dict(reply, fit=fit), profile, state["hours"])
        reply.pop("fit", None)
    else:
        if any(c["result"] == "unknown" for c in remaining):
            reply["answer"] += "\n건너뛴 요건은 확인 필요로 남겼어요."
        if has_notice:
            reply["answer"] += "\n개인 자격과 근무 여건은 공고에서 직접 확인해 주세요. 채팅에 입력할 필요는 없어요."
    state["stage"] = "done"
    return reply


def continue_learning(message, profile, job_id):
    """상담 중인 답변만 처리한다. 다른 질문은 일반 채팅에 넘긴다."""
    state = profile.get("_learning", {})
    stage = state.get("stage")
    if message in ("상담 종료", "상담 중단", "그만") and stage:
        profile.pop("_learning")
        profile.pop("_asking_interest", None)
        return make_reply("ok", "직무 상담을 종료했어요. 근무조건은 이 대화에 남겨 둘게요.")
    # 번호가 있어도 명시적인 새 요청은 일반 도구 선택으로 넘긴다.
    if stage and (re.search(r"통계(?:를|로|가|는|\s*(?:보여|알려|조회|내줘|[.?!]?$))|언급\s*비율", message) or
                  (job_id is not None and (re.search(r"로드맵|지원\s*조건\s*분석|직무\s*적합도", message)
                                           or requests_analysis(message)))):
        end_questions(profile, job_id)
        return None
    if stage == "goal":
        if re.fullmatch(r"(?:공부|직무탐색|공부할직무|공부하고싶어|바로지원|지원)(?:요|할래|할게)?[.!]?", "".join(message.split())):
            args = personalized_search({"top_k": 5}, profile)
            if "지원" in message:
                from rag.jobs import search_jobs

                jobs = search_jobs(**args, profile=search_profile(profile))
                profile.pop("_learning")
                profile.pop("_asking_interest", None)
                if not jobs:
                    return make_reply("no_data", "조건에 맞는 공고가 없어요. 조정할 조건이 있나요?")
                return make_reply("ok", "지원할 공고를 골라 주세요.", jobs)
            if not args["query"] and not args["filters"]:
                return ask_condition(profile)
            return explore(profile, args)
        return None

    if stage == "criteria" and message.rstrip(".! ") in ("아무거나", "상관없어", "상관없어요", "전체"):
        return explore(profile, personalized_search({}, profile))

    if stage == "choose":
        options = state["options"]
        chosen = job_id if job_id is not None else _choose(message, options)
        if chosen in [row["posting_job_id"] for row in options]:
            profile["_learning"] = dict(job_id=chosen, career=profile.get("career"), answers=[], stage="start")
            return _advance(profile)
        if re.fullmatch(r"\d+(?:번|번째)?(?:\s*공고)?|잘 모르겠어요|모르겠어", message):
            return make_reply("ok", "목록 안의 번호나 직무명을 골라 주세요.", options)
        return None

    if stage not in ("start", "career", "check", "hours"):
        return None
    if re.search(r"(?:새|다른|다시).*(?:공고|직무|추천|검색)|공고.*(?:찾아|추천|검색)", message):
        profile.pop("_learning")
        return None
    if job_id is not None and job_id != state["job_id"]:
        profile.pop("_learning")
        return None
    if profile.get("career") != state["career"]:
        state.update(stage="start", career=profile.get("career"), answers=[])
        state.pop("skip_rest", None)
    if state["stage"] == "career":
        track = career_reply(message)
        if not track:
            return make_reply("ok", "지원할 전형을 ‘신입’ 또는 ‘경력’으로 알려 주세요.")
        profile["career"] = state["career"] = track
    elif state["stage"] == "check" and split_personal_condition(state["question"])[1]:
        # 저장된 이전 상담에 남은 개인 자격 질문은 답변으로 기록하지 않는다.
        state.pop("question")
    elif state["stage"] == "check" and "".join(message.split()) == "나머지건너뛰기":
        state["skip_rest"] = True
        state.pop("question")
    elif state["stage"] == "check":
        result = _answer(message, state["question"])
        if result is None:
            return make_reply("ok", _question(state["question"]))
        state["answers"].append(dict(state.pop("question"), result=result))
    elif state["stage"] == "hours":
        match = re.fullmatch(r"(?:주|일주일에)?\s*(\d{1,3})\s*(?:시간)?[.!]?", message)
        if message in ("모르겠어요", "모르겠어", "건너뛰기", "패스"):
            state["hours"] = None
        elif match and 1 <= int(match[1]) <= 168:
            state["hours"] = int(match[1])
        else:
            return make_reply("ok", "주당 학습 시간을 1~168시간 사이로 적거나 ‘건너뛰기’라고 해 주세요.")
    state["stage"] = "start"
    return _advance(profile)
