"""CareerChat v3. 질문의 의도를 확인해 검색·추천·통계·분석·로드맵을 연결한다."""
import json
import logging
import re

from agent import learning
from agent.analysis import analyze_skills, get_job_detail, make_reply, scoring_profile
from agent.llm import ModelReplyError, explain_jobs, get_client, select_tool
from agent.profile import (FIT_GUIDE, describe_search, has_fit_evidence, personalized_search,
                           recover_profile, remember, requests_analysis, search_profile)
from agent.search_context import (KEEP_CONDITIONS, check_search_request, check_statistics_request, interest_scope, merge_search,
                                  previous_search, search_snapshot)
from rag.recommend import requested_role, title_matches


ASK_INTEREST = "어떤 일을 해 보고 싶으세요? 아직 모르겠다면 원하는 근무 지역이나 해 본 일 한 가지만 알려 주세요."
JOB_WISH = re.compile(r"(?:나(?:는|도)?|저(?:는|도)?)?(?:일하고|취업하고)싶(?:어|어요|다|습니다)[.!?~]*")
PERSONAL_REQUEST = re.compile(
    r"(?:나한테|저한테|내게|저에게|나에게|(?:내|제)(?:스펙|조건|프로필|역량|이력(?:서)?))"
    r".{0,20}(?:맞는|맞게|적합한|어울리는|맞춰|기반으로).{0,12}(?:공고|채용|일자리|포지션).{0,10}(?:추천|찾아|보여|검색)"
    r"|(?:공고|일자리|포지션).{0,8}(?:내|제)(?:스펙|조건|프로필|역량|이력(?:서)?)에?맞(?:게|춰)(?:서)?(?:추천|찾아|보여|검색)"
)
SAVE_ONLY = re.compile(r"(?:저장|기록|수정|등록)만(?!하지|말고|해두지)")
INTRO = re.compile(
    r"스택은|사용가능|사용할줄|할줄알|보유(?:중|했|하고)|전공이|경력\d+(?:\.\d+)?년(?:차|이|입)"
    r"|프로젝트.{0,40}(?:수행|구현|진행|개발|완료)했"
)
JOB_REQUEST = re.compile(
    r"(?:공고|일자리|채용정보|포지션)(?:를|을)?(?:\d{1,2}(?:개|건|곳))?(?:만|좀)?"
    r"(?:찾아|보여|추천해?|검색해?)(?:줘|주세요|줄래|부탁해)?[요.!?~]*$"
)

PERSONAL_WINDOW = 20
NO_STATS = "조건에 맞는 검수 포지션이 없어 비율을 계산할 수 없습니다."


def _personal_request(text, job_id):
    """자기소개에 구직 요청이 이어지면 처음부터 직무와 프로필을 함께 받는 검색 도구를 쓴다."""
    if SAVE_ONLY.search(text) or re.search(r"추천(?:은|을)?(?:하지|해주지|말|필요없)", text):
        return False
    if PERSONAL_REQUEST.search(text) or (JOB_REQUEST.search(text) and (
            INTRO.search(text) or re.search(r"(?:내가|제가)지원할", text))):
        return True
    return (job_id is None and bool(re.search(r"포트폴리오|포폴|이력서", text))
            and not re.search(r"작성법|피드백|첨삭|어떻게|[?]", text))


def _score_candidates(hits, profile):
    """후보의 전체 요건을 조회해 포지션별로 평가한다."""
    from rag.jobs import get_job_details

    details = get_job_details([hit["posting_job_id"] for hit in hits])
    scored = []
    for hit in hits:
        job_id = hit["posting_job_id"]
        if job_id not in details:
            continue
        analysis = analyze_skills(job_id, profile, job=details[job_id], include_fit=True)
        scored.append((analysis.get("fit", {}).get("rate"), hit, analysis))
    return scored


def _fit_reason(analysis):
    """최종 목록에 남은 포지션만 점수 근거와 확인할 요건을 요약한다."""
    checks = analysis["checks"]
    fit = analysis.get("fit", {})
    items = fit.get("items", [])
    parts = [fit["summary"] if checks else "직무적합도 산정 보류 · " + analysis["answer"]]
    confirmed, duration_checks = [], []
    for item in items:
        if item["score"] != 100:
            continue
        if item.get("duration") and checks[item["check_index"]]["result"] == "unknown":
            duration_checks.append(" ".join(item["evidence"].split()))
        else:
            confirmed.append(item["name"])
    credit = [item["reason"] for item in items if item["score"] and "지식 인정" in item["reason"]]
    pending = next((item for item in items if not item["has_evidence"]), None)
    missing = next((c for c in checks if c["kind"] == "required" and c["result"] == "unmet"), None)
    if confirmed:
        parts.append("100점 역량: " + ", ".join(confirmed[:2]))
    if duration_checks:
        parts.append("작업 경험은 인정했지만 요구 기간은 확인이 필요해요. " + " / ".join(duration_checks[:2]))
    if credit:
        parts.append(", ".join(dict.fromkeys(credit)))
    if pending:
        parts.append("확인할 역량: " + pending["name"][:85])
    if missing:
        parts.append("필수 미충족: " + missing["evidence"][:85])
    return " · ".join(parts)


def _related_ids(role, hits):
    return {hit["posting_job_id"] for hit in hits if role and not title_matches(role, hit["role"])}


def _recommend(hits, profile, limit, role=""):
    """희망 직무 안에서 적합도 순으로 정렬한다. 빈자리는 기존 검색 순으로 채운다."""
    profile = scoring_profile(profile)
    related_ids = _related_ids(role, hits)
    ranked = _score_candidates(hits[:PERSONAL_WINDOW], profile)
    # 검색 단계가 희망 직무를 먼저 반환한다. 관련 직무만 남았다면 재정렬할 필요가 없다.
    reserve = hits[PERSONAL_WINDOW:]
    needs_scores = sum(rate is not None for rate, _, _ in ranked) < limit
    if reserve and (len(ranked) < limit or (needs_scores and reserve[0]["posting_job_id"] not in related_ids)):
        ranked.extend(_score_candidates(reserve, profile))
    if not ranked:
        return make_reply("no_data", "공고 상세 정보가 변경됐어요. 다시 검색해 주세요.")

    total = len(ranked)
    direct, related = [], []
    for item in ranked:
        group = related if item[1]["posting_job_id"] in related_ids else direct
        group.append(item)
    # 직무가 다른 후보는 서로 다른 요건의 점수로 비교하지 않고 벡터 검색 순서를 유지한다.
    direct.sort(key=lambda item: (item[0] is None, -(item[0] or 0)))
    ranked = (direct + related)[:limit]
    deferred = sum(rate is None for rate, _, _ in ranked)
    if deferred == len(ranked):
        intro = "표시된 공고는 모두 직무적합도 산정을 보류했어요. 공고별 사유를 확인해 주세요."
    else:
        intro = f"후보 {total}건 중 {len(ranked)}건을 추천해요."
        if sum(rate is not None for rate, _, _ in direct[:limit]) > 1:
            intro += " 희망 직무 안에서는 적합도순으로 정렬했어요." if role else " 직무적합도순으로 정렬했어요."
            intro += " 동점이면 검색 순서를 유지해요."
        intro += " 근거가 부족한 역량은 0점으로 계산해요."
        if deferred:
            intro += f" 산정을 보류한 공고 {deferred}건은 점수 없이 표시했어요."
    if len(ranked) > len(direct):
        intro += " 관련 직무는 검색어와 공고 내용의 유사도 순서예요."
    lines = [intro]
    for i, (_, hit, analysis) in enumerate(ranked, 1):
        reason = _fit_reason(analysis)
        if hit["posting_job_id"] in related_ids:
            reason = "관련 직무 · " + reason
        lines.append(f"{i}. {hit['company']} · {hit['role']} — {reason}")
    reply = make_reply("ok", "\n\n".join(lines), [hit for _, hit, _ in ranked])
    _label_roles(reply, role, related_ids)
    return reply


def _label_roles(reply, role, related_ids=None):
    """표시한 카드만 집계한다. 별도 메타데이터를 써서 분석용 Source 규격을 유지한다."""
    rows = reply["sources"]
    if not role or not rows:
        return
    ranked = related_ids is not None
    if not ranked:
        related_ids = _related_ids(role, rows)
    related = [r["posting_job_id"] for r in rows if r["posting_job_id"] in related_ids]
    reply["related_job_ids"] = related
    if not related:
        return
    direct = len(rows) - len(related)
    if direct:
        notice = f"표시한 {len(rows)}건 중 ‘{role}’ 직무군은 {direct}건이고, 나머지 {len(related)}건은 관련 직무예요."
    else:
        notice = f"이번 추천 목록에 ‘{role}’ 직무군 공고는 없어요. 관련 직무 {len(related)}건을 참고해 주세요."
    reply["answer"] = notice + ("\n\n" + reply["answer"] if ranked else "")


def _statistics(args):
    from rag.jobs import get_skill_stats

    stats = get_skill_stats(**args)
    total, matched, skill = stats["total"], stats["matched"], stats["skill"]
    if total == 0:
        return make_reply("no_data", NO_STATS, stats=stats)

    conditions = ", ".join(map(str, (args.get("filters") or {}).values()))
    label = {"preferred": "우대", "required": "필수"}.get(args.get("requirement_type"), "필수 또는 우대")
    scope = f"{conditions} 조건의 " if conditions else "전체 "
    answer = (
        f"{scope}검수 포지션 {total}건 중 ‘{skill}’ 언급은 {matched}건({stats['rate']:.1%})입니다. "
        f"{label} 요건의 태그와 원문을 확인하고, 같은 포지션은 한 번만 셌어요."
    )
    return make_reply("ok", answer, stats=stats)


def _summary(args):
    from rag import statistics
    from rag.jobs import statistics_rows

    filters, rows = statistics_rows(args.get("filters"), sizes=args["group_by"] == "company_size")
    if not rows:
        return make_reply("no_data", NO_STATS)
    return make_reply("ok", statistics.summarize(
        rows, filters, group_by=args["group_by"], skill=args.get("skill"),
        requirement_type=args.get("requirement_type"), certificates_only=args.get("certificates_only", False),
    ))


def _execute(name, args, profile, job_id):
    """모델은 도구를 고르고, 서버가 실제 ID와 프로필을 넣어 실행한다."""
    if name == "search_jobs":
        from rag.jobs import search_jobs

        hits = search_jobs(**args, profile=search_profile(profile))
        if not hits:
            if args.get("within_ids"):
                count = len(args["within_ids"])
                return make_reply("no_data", f"직전 목록 {count}개 중에는 조건을 충족하는 공고가 없어요. "
                                  "접수 중인 전체 공고에서 이 조건으로 찾아볼까요?")
            scope = describe_search(args, profile)
            return make_reply("no_data", f"조건에 맞는 채용공고를 찾지 못했습니다.\n{scope}\n지역이나 요건 범위를 넓혀서 다시 검색해 볼까요?".strip())
        return make_reply("ok", f"채용 포지션 {len(hits)}건을 찾았습니다.", hits)

    if name == "summarize_jobs":
        return _summary(args)

    if name == "get_skill_stats":
        return _statistics(args)

    if job_id is None:
        return make_reply("ok", "먼저 추천 목록에서 확인할 공고를 골라 주세요.")

    if name == "get_job_detail":
        job = get_job_detail(job_id)
        if job is None:
            return make_reply("no_data", "해당 포지션이 없습니다.")
        source = job.copy()
        requirements = source.pop("requirements")
        # 짧은 인용문에서 '필수/우대'가 빠져도 모델이 분류를 확인할 수 있게 한다.
        labels = {"required": "필수", "preferred": "우대"}
        source["excerpt"] = "\n".join(
            f"[{req['applies_to']} · {labels[req['kind']]}] {req['evidence']}"
            for req in requirements
        )
        return make_reply("ok", f"{job['company']}의 {job['role']} 공고입니다.", [source])

    analysis = analyze_skills(job_id, profile, include_fit=name == "build_roadmap")
    if name == "build_roadmap" and analysis["status"] == "ok" and analysis["checks"]:
        from agent.roadmap import build_roadmap

        plan = build_roadmap(analysis, learning.public_profile(profile))
        analysis = dict(analysis, status=plan["status"], answer=plan["answer"])
    analysis.pop("fit", None)
    return analysis


def _model_context(message, profile, job_id, personal_request, study, previous, result_count):
    """모델에는 선택 여부와 직전 검색 조건을 전달한다. 공고 ID와 전체 프로필은 서버에 둔다."""
    if job_id is None:
        selection = "선택된 공고가 없다. 상세·분석·로드맵 요청은 도구 호출 없이 '먼저 공고를 선택해 주세요.'라고 답한다."
    else:
        selection = "공고 한 건이 이미 선택되어 있다. 이 공고에 관한 질문은 이름이나 번호를 되묻지 말고 도구를 호출한다."
    if profile.get("_asking_interest"):
        selection += ("\n직전에 희망 직무나 보유 기술을 물었다. 답을 주면 search_jobs(use_profile=true)로 이어간다. "
                      "희망 직무와 근무 지역은 filters.role, filters.location에 담고 신입·경력과 보유 기술은 "
                      "profile_update에 담는다. 기술명만 보고 직무를 추측하지 않는다.")
    if personal_request:
        selection += ("\n지금은 맞춤 공고 추천 요청이다. 서버에서 기존 프로필을 적용하므로 다시 묻지 않는다. "
                      "이번 발화에서 새로 밝힌 이력은 profile_update에, 요청한 직무·지역·전형은 filters에 넣는다.")
    if study:
        selection += ("\n직무 탐색을 위한 검색이다. 공부는 상담 목적이다. 공부, 준비 부족 등은 검색어나 프로필에 넣지 않는다. "
                      "학습 의사만 표현한 경우 query는 빈 문자열이다. 'SQL부터 공부하고 싶다'의 query는 'SQL'이다. "
                      "희망 직무가 없으면 추측하지 않는다. 근무조건은 profile_update에 넣는다.")
    inputs = [{"role": "user", "content": message}]
    if profile.get("_reference_role") and job_id is None:
        inputs.insert(0, {"role": "user", "content": "이전 참고 직무 " + profile["_reference_role"]})
    if previous:
        context = json.dumps({"조건": previous, "직전 결과 수": result_count}, ensure_ascii=False)
        inputs.insert(0, {"role": "assistant", "content": "직전 검색 " + context})
    last_stats = profile.get("_last_stats")
    if last_stats:
        inputs.insert(-1, {"role": "assistant", "content": "직전 통계 조건 " + json.dumps(last_stats, ensure_ascii=False)})
        selection += ("\n직전 통계를 '표로 보여줘'처럼 형식만 바꿔 달라면 skill, filters, requirement_type을 "
                      "유지해 summarize_jobs를 호출한다. '그중 우대만 몇 개야?'는 직전 통계의 "
                      "requirement_type만 변경한다. 자격증을 직무 필터로 넣지 않는다. "
                      "별개의 새 질문에 이전 조건을 추가하지 않는다.")
    return inputs, selection


def _references(message, role, profile):
    from rag.chat.answers import reference_reply
    from rag.skill_evidence import search_skill_evidence

    result = reference_reply(message, role, search_skill_evidence)
    if not result:
        return make_reply("no_data", "해당 직무에 대한 참고 문구를 찾지 못했어요.")
    profile["_reference_role"] = role
    return dict(make_reply("ok", result["answer"]), references=result["sources"])


def _search(args, message, profile, *, personal, study, interest=None):
    """검색 조건을 정리하고, 맞춤 추천에만 후보 확장과 직무적합도 평가를 적용한다."""
    if study:
        learning.clean_study_terms(args)
    changes = args.pop("profile_update", {})
    # 프로필에서 추가한 기술·자격증은 다음 검색 때 최신 프로필로 다시 구성한다.
    user_query = args["query"]
    if personal:
        remember(profile, changes, message)
        args = personalized_search(args, profile, changes, interest=interest)
        criteria = any(args.get(k) for k in ("query", "filters", "skills", "certificates", "requirement_type"))
        if study:
            if not criteria:
                return learning.ask_condition(profile)
            return learning.explore(profile, args)
        if (learning.only_conditions(profile) and not args.get("filters", {}).get("role")
                and not re.search("공고|추천|찾아|검색|지원|채용", message)):
            return learning.ask_goal(profile)
        if not criteria:
            profile["_asking_interest"] = True
            return make_reply("ok", ASK_INTEREST)
    profile.pop("_asking_interest", None)
    profile.pop("_learning", None)

    # 검색 범위와 화면에 표시할 개수를 분리한다. 후속 검색에는 요청 개수만 보존한다.
    rank_by_fit = personal and has_fit_evidence(profile)
    role = requested_role(args.get("filters", {}).get("role"), user_query)
    lookup = dict(args, top_k=PERSONAL_WINDOW, include_reserve=True) if rank_by_fit else args
    reply = _execute("search_jobs", lookup, profile, None)
    if rank_by_fit and reply["sources"]:
        scoring = dict(profile)
        if args.get("filters", {}).get("career"):
            scoring["career"] = args["filters"]["career"]
        reply = _recommend(reply["sources"], scoring, args.get("top_k", 5), role)
    else:
        _label_roles(reply, role)
    if personal and reply["sources"]:
        if not rank_by_fit:
            reply["answer"] += " " + FIT_GUIDE
        scope = describe_search(args, profile)
        if scope:
            reply["answer"] += "\n\n" + scope
    if reply["status"] in ("ok", "no_data"):
        context_args = dict(args, query=user_query, use_profile=personal)
        reply["search_context"] = search_snapshot(context_args, reply["sources"])
    if reply["sources"] and args.get("filters", {}).get("career"):
        reply["search_career"] = args["filters"]["career"]
    return reply


def _chat(client, message, profile, job_id, personal_request, study, delegate_actions):
    """도구를 선택한 뒤 요청된 기능 한 가지만 실행한다."""
    previous, ids = previous_search(profile)
    inputs, guidance = _model_context(message, profile, job_id, personal_request, study, previous, len(ids))
    last_stats = profile.pop("_last_stats", None)
    # 명시적인 공고 재검색은 직전 답변에서 임의로 몇 건을 추려 답하지 않도록 한다.
    repeat_search = bool(previous and KEEP_CONDITIONS.search(message) and JOB_REQUEST.search("".join(message.split())))
    call = select_tool(client, inputs, guidance, force_search=personal_request or repeat_search)
    name, args = (None, {}) if isinstance(call, str) else (call.name, call.args)
    reanalysis = job_id is not None and requests_analysis(message)
    # 선택 공고의 적합도 재분석에서는 도구가 달라도 검증된 이력 변경분만 가져온다.
    if reanalysis and re.search(r"적합\s*도", message):
        update = args if name == "save_profile" else args.get("profile_update", {})
        name, args = "analyze_skills", {"profile_update": update}
    # 명시적인 통계 후속 질문은 앞서 추천한 공고 목록으로 범위가 바뀌지 않게 한다.
    stats = args if name in ("get_skill_stats", "summarize_jobs") else {}
    check_statistics_request(stats, message, last_stats)
    if stats:
        tool = "summarize_jobs" if "group_by" in stats else "get_skill_stats"
        reply = _execute(tool, stats, profile, job_id)
        if reply["status"] in ("ok", "no_data"):
            profile["_last_stats"] = stats
        return reply

    if name is None:
        if not reanalysis:
            return make_reply("ok", call)
        # 모델이 설명만 돌려줘도 선택한 공고의 점수는 실제 이력으로 다시 계산한다.
        name, args = "analyze_skills", {}
    if name in ("save_profile", "search_jobs", "analyze_skills", "build_roadmap"):
        changes = args if name == "save_profile" else args.pop("profile_update", {})
        recover_profile(changes, message)
        if SAVE_ONLY.search("".join(message.split())):
            # 직전에 희망 조건을 물었더라도 저장만 요청하면 추천을 이어가지 않는다.
            profile.pop("_asking_interest", None)
            if not changes:
                return make_reply("ok", "프로필에 저장할 내용을 알려 주세요.")
            remember(profile, changes, message)
            return make_reply("ok", "이 대화의 프로필에 반영했어요.")
        # 직전에 로드맵을 요청했더라도 새 경험과 재분석 요청은 선택한 공고에 적용한다.
        if reanalysis and changes:
            name = "analyze_skills"
        if name == "search_jobs" and changes:
            args["profile_update"] = changes
        if name in ("analyze_skills", "build_roadmap") and job_id is not None and changes:
            remember(profile, changes, message)
    if delegate_actions and name in ("analyze_skills", "build_roadmap"):
        return dict(make_reply("ok", ""), action="analyze" if name == "analyze_skills" else "roadmap")
    if name == "find_references":
        return _references(message, args["role"], profile)
    interest = interest_scope(message) if profile.get("_asking_interest") else {}
    if name == "search_jobs":
        if hint := check_search_request(args, message, previous):
            return make_reply("ok", hint)
        args = merge_search(args, previous, ids)
        if args is None:
            return make_reply("ok", "이어갈 공고 목록이 없어요. 희망 조건을 알려 주시면 새로 찾을게요.")
    elif name == "save_profile":
        if interest:
            args.setdefault("preferences", {}).setdefault("role", interest["role"])
        if not any(args.values()) and "experience_years" not in args:
            return make_reply("ok", ASK_INTEREST)
        remember(profile, args, message)
        if learning.only_conditions(profile) and not study and not personal_request:
            return learning.ask_goal(profile)
        if not profile.get("_asking_interest") and not personal_request:
            return make_reply("ok", "이 대화의 프로필에 반영했어요. ‘나한테 맞는 공고 찾아줘’라고 말해 보세요.")
        # 사용자가 직전 질문에 답했다면 원래 요청했던 추천을 마저 진행한다.
        name, args = "search_jobs", {"query": "", "top_k": 5, "use_profile": True}

    if name == "search_jobs":
        personal = args.pop("use_profile") or personal_request or bool(args.get("profile_update")) or bool(interest)
        reply = _search(args, message, profile, personal=personal, study=study, interest=interest)
        if personal or reply.get("related_job_ids"):
            return reply
    else:
        reply = _execute(name, args, profile, job_id)
    # 일반 검색과 공고 상세만 모델이 설명한다.
    if name in ("search_jobs", "get_job_detail") and reply["sources"]:
        reply["answer"] = explain_jobs(client, call, reply["sources"])
    return reply


def chat(message: str, profile: dict, posting_job_id: int | None = None, *, delegate_actions=False) -> dict:
    if not isinstance(message, str) or not message.strip():
        return make_reply("error", "질문을 입력해 주세요.")
    if not isinstance(profile, dict) or (posting_job_id is not None and type(posting_job_id) is not int):
        return make_reply("error", "프로필과 선택한 포지션 번호를 확인해 주세요.")

    try:
        message = message.strip()
        followup = learning.continue_learning(message, profile, posting_job_id)
        if followup is not None:
            if not delegate_actions:
                # v3 기본 응답의 필드를 유지한다. 통합 화면에서는 일정도 함께 렌더링한다.
                followup.pop("plan", None)
            return followup
        compact = "".join(message.split())
        wish = bool(JOB_WISH.fullmatch(compact))
        study = posting_job_id is None and learning.wants_study(compact, profile)
        if posting_job_id is None and not study and learning.wants_goal(compact, profile, wish):
            return learning.ask_goal(profile)
        personal = wish or study or _personal_request(compact, posting_job_id)
        if wish:
            criteria = personalized_search({}, profile)
            if not criteria["query"] and not criteria["filters"]:
                profile["_asking_interest"] = True
                return make_reply("ok", ASK_INTEREST)
        with get_client() as client:
            return _chat(client, message, profile, posting_job_id, personal, study, delegate_actions)
    except ModelReplyError as exc:
        return make_reply("error", str(exc))
    except Exception as exc:
        # DB 주소나 API 키가 포함될 수 있는 오류 원문은 노출하지 않는다.
        logging.warning("채팅 처리 실패 (%s)", type(exc).__name__)
        module = type(exc).__module__.split(".")[0]
        if module == "psycopg":
            return make_reply("error", "공고 DB 조회에 실패했어요. DB 연결과 접근 권한을 확인해 주세요.")
        if module == "openai":
            return make_reply("error", "AI 서비스에 연결하지 못했어요. 잠시 후 다시 시도해 주세요.")
        return make_reply("error", "답변을 만드는 중 문제가 생겼습니다. 잠시 후 다시 시도해 주세요.")
