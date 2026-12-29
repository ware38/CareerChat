"""C 담당. B의 분석 결과로 취업 준비 순서와 자격증 일정을 만든다. (함수 명세 v3)"""
import json
import os
import re

from agent.certificates import find_certificates, get_schedules, related_certificates
from agent.conditions import DURATION, split_personal_condition
from agent.materials import search
from agent.fit import ELIGIBILITY, assess_fit
from agent.programs import describe, recommend

MAX_CERTIFICATES = 3
MAX_MATERIALS = 4
ADVICE_RULES = """너는 취업 준비를 돕는 상담사다. 주어진 준비 순서를 바탕으로 한국어 존댓말로 조언한다.
- 각 번호(order)의 조언을 그 번호 칸에 한두 문장으로 쓴다. 번호와 항목 이름은 다시 쓰지 않는다.
- '보완'은 일주일 안에 시작할 수 있는 구체적인 연습 과제를 제안한다.
- credit에 있는 기술·교육·자격증은 이미 확인한 근거다. 해당 지식을 적용할 과제를 제안한다.
- '확인'은 경험이 없을 경우를 위한 연습 과제만 쓴다. 확인 질문은 화면에서 따로 붙인다.
- 지원 조건의 충족 여부나 경험의 유무를 판단하지 않는다.
- 우대 조건이 부족해도 지원할 수 있다. 합격 가능성은 말하지 않는다.
- material이 있으면 그 자료의 내용에 맞춰 할 일을 제안하고 자료 이름을 말한다. 없는 자료를 지어내지 않는다.
- 링크 주소는 쓰지 않는다.
- 날짜와 시험 일정은 쓰지 않는다. 사용자가 말하지 않은 경험을 지어내지 않는다."""


def _plan_checks(analysis, profile):
    """B의 원래 지원 자격 판정은 보존하고 준비할 항목만 만든다."""
    checks = analysis["checks"]
    fit = analysis.get("fit")
    if fit is None:
        # 예전 v3 호출부는 이미 전달된 정보만 이용한다. 외부 조회는 하지 않는다.
        fit = assess_fit(checks, profile).as_dict()
    groups = {}
    for unit in fit["items"]:
        groups.setdefault(unit["check_index"], []).append(unit)

    todo, notices = [], []
    for index, check in enumerate(checks):
        work, notice = split_personal_condition(check)
        if notice and check["result"] != "met":
            notices.append(("필수" if check["kind"] == "required" else "우대", notice))
        if work is None:
            continue
        check = work
        units = groups.get(index)
        if not units or check["kind"] != "required" or check["result"] == "unmet":
            todo.append(check)
            continue
        for unit in units:
            part = dict(check, name=unit["name"], evidence=unit["evidence"])
            if check["result"] == "unknown" and unit["duration"]:
                todo.append(dict(part, name=unit["name"] + " · 수행 기간 확인", duration=True))
                continue
            if unit["score"] == 100 and not unit["review"]:
                continue
            if unit["review"]:
                todo.append(part)
            elif unit["score"] == 50:
                todo.append(dict(part, result="practice", credit=unit["reason"]))
            elif unit["has_evidence"]:
                todo.append(dict(part, result="unmet"))
            else:
                todo.append(part)
    return todo, notices


def _make_steps(checks):
    steps = []
    for result, action in (("unmet", "보완"), ("practice", "보완"), ("unknown", "확인")):
        for item in sorted(checks, key=lambda c: c["kind"] != "required"):
            if item["result"] == result:
                step = dict(order=len(steps) + 1, action=action, name=item["name"])
                if item.get("credit"):
                    step["credit"] = item["credit"]
                if item.get("duration") or DURATION.search(item["evidence"]):
                    step["duration"] = True
                steps.append(step)
    return steps


def _pick_certificates(checks, profile):
    """요건에 적힌 자격증을 먼저, 부족한 기술과 관련된 자격증을 다음으로 고른다."""
    owned = " / ".join(profile.get("certificates") or [])
    todo = [c for c in checks if c["result"] != "met" and not DURATION.search(c["evidence"])]
    names = [n for c in todo for n in find_certificates(f"{c['name']} {c['evidence']}")]
    names += [n for c in todo if c["result"] == "unmet" for n in related_certificates(c["name"])]
    return [n for n in dict.fromkeys(names) if n not in find_certificates(owned)][:MAX_CERTIFICATES]


def _fixed_check(step):
    """지원 자격과 수행 기간은 모델이 추정하지 않고 공고 기준을 안내한다."""
    if step.get("duration"):
        return "해당 작업을 직접 수행한 기간이 공고의 기준에 맞는지 확인해 보세요."
    if step["action"] == "확인" and ELIGIBILITY.search(step["name"]):
        return "프로필만으로 판단하기 어려워요. 공고의 기준과 본인의 지원 자격을 대조해 주세요."
    return None


def _step_text(step, task):
    fixed = _fixed_check(step)
    if fixed:
        return fixed
    if step["action"] == "확인":
        question = "관련 경험이나 자격이 있나요?"
        return question + " 없다면 다음 연습부터 시작해 보세요. " + task if task else question
    if task:
        return task
    if step.get("credit"):
        return f"{step['credit']} (50점). 이 기술을 적용한 작업과 결과물을 정리해 보세요."
    return "먼저 보완해 보세요."


def _render(steps, advice):
    return "\n".join(f"{s['order']}. {s['name']}: {_step_text(s, advice.get(s['order']))}" for s in steps)


def _pick_materials(steps, client):
    """준비 순서대로 학습 자료를 찾는다. 같은 자료는 한 번만 쓴다."""
    found = search([s["name"] for s in steps], client)
    picked = {}
    for s in steps:
        for _, item in found[s["name"]]:
            if len(picked) < MAX_MATERIALS and item not in picked.values():
                picked[s["name"]] = item
    return picked


def _links(materials):
    """링크는 모델이 쓰지 않고 저장한 자료에서 그대로 붙인다."""
    if not materials:
        return ""
    return "\n\n**참고 자료**\n" + "\n".join(
        f"- {name}: [{m['title']}]({m['url']}) ({m['language']})" for name, m in materials.items())


def _format(steps):
    """항목마다 조언 칸을 하나씩 만들어 모델이 항목을 늘리거나 빠뜨리지 못하게 한다."""
    keys = [str(s["order"]) for s in steps]
    schema = dict(type="object", properties={k: dict(type="string") for k in keys},
                  required=keys, additionalProperties=False)
    return dict(format=dict(type="json_schema", name="advice", strict=True, schema=schema))


def _advice(client, steps, checks, profile, materials):
    """모델이 쓴 조언. 실패하거나 날짜를 지어내면 기본 문장을 쓴다."""
    basic = _render(steps, {})
    tasks = [s for s in steps if not _fixed_check(s)]
    if client is None or not tasks:
        return basic
    kinds = {c["name"]: "필수" if c["kind"] == "required" else "우대" for c in checks}
    data = dict(steps=[dict(s, kind=kinds[s["name"]], material={k: materials[s["name"]][k] for k in ("title", "summary")}
                             if s["name"] in materials else None) for s in tasks],
                profile={k: profile[k] for k in ("major", "career", "skills", "certificates", "projects")
                         if profile.get(k)})
    try:
        response = client.responses.create(
            model=os.getenv("LLM_MODEL", "gpt-4o-mini"), instructions=ADVICE_RULES,
            input=json.dumps(data, ensure_ascii=False), text=_format(tasks), store=False)
        advice = json.loads(response.output_text)
        lines = {s["order"]: " ".join(advice[str(s["order"])].split()) for s in tasks}
    except Exception as error:  # 모델 장애가 나도 준비 순서는 보여준다
        print(f"[조언 생성 실패] {type(error).__name__}")
        return basic
    for order, line in list(lines.items()):
        if re.search(r"20\d\d|\d{1,2}월\s*\d{1,2}일|https?://|충족|미달|하셨|보유하고 계|이미 .*있으", line):
            del lines[order]
    return _render(steps, lines)


def _default_client():
    from dotenv import load_dotenv
    load_dotenv()
    if not os.getenv("OPENAI_API_KEY"):
        return None
    from openai import OpenAI
    return OpenAI(timeout=90, max_retries=1)


def build_roadmap(analysis: dict, profile: dict, *, client=None) -> dict:
    """B의 분석 결과 전체와 프로필 → status, answer, steps, certificates."""
    out = dict(status=analysis["status"], answer=analysis["answer"], steps=[], certificates=[])
    if analysis["status"] != "ok":
        return out
    checks = analysis["checks"]
    if len(analysis["sources"]) != 1 or not checks:
        return dict(out, status="no_data", answer="먼저 포지션 한 건의 요건을 분석해 주세요.")
    checks, notices = _plan_checks(analysis, profile)
    steps = _make_steps(checks)
    if not steps and not notices:
        return dict(out, answer="현재 확인된 보완 항목이 없습니다. 지원 전에 공고 원문을 한 번 더 확인하세요.")
    certificates = [row for name in _pick_certificates(checks, profile)
                    for row in get_schedules(name)]
    trainable = [s for s in steps if not _fixed_check(s)]
    materials = {}
    if trainable:
        client = client or _default_client()
        materials = _pick_materials(trainable, client)
    answer = _advice(client, steps, checks, profile, materials) + _links(materials)
    if notices:
        lines = ["**공고에서 직접 확인할 조건**", "해당 여부와 필요한 증빙은 공고 원문에서 확인해 주세요."]
        for kind, notice in notices:
            lines.append(f"- {kind} · {notice}")
            steps.append(dict(order=len(steps) + 1, action="확인", name=notice))
        answer = (answer + "\n\n" + "\n".join(lines)).strip()
    if trainable:
        answer += describe(recommend(trainable, analysis["sources"][0].get("role") or "", career=profile.get("career")))
    # 점수 근거는 조언에만 쓰고 화면으로 내보내는 steps는 v3 규격을 유지한다.
    public_steps = [{k: step[k] for k in ("order", "action", "name")} for step in steps]
    return dict(out, answer=answer, steps=public_steps, certificates=certificates)
