"""C 담당. B의 분석 결과로 취업 준비 순서와 자격증 일정을 만든다. (함수 명세 v3)"""
import json
import os
import re

from agent.certificates import find_certificates, get_schedules, related_certificates

MAX_CERTIFICATES = 3
ADVICE_RULES = """너는 취업 준비를 돕는 상담사다. 주어진 준비 순서를 바탕으로 한국어 존댓말로 조언한다.
- 주어진 순서대로 항목마다 한 줄씩, '1. 항목: 할 일' 형식으로 쓴다.
- '보완'은 일주일 안에 시작할 수 있는 구체적인 연습 과제를 제안한다.
- '확인'은 경험이 있는지 묻는 질문으로 쓴다. 경험이 없다고 단정하지 않는다.
- 우대 조건이 부족해도 지원할 수 있다. 합격 가능성은 말하지 않는다.
- 날짜와 시험 일정은 쓰지 않는다. 사용자가 말하지 않은 경험을 지어내지 않는다."""


def _make_steps(checks):
    steps = []
    for result, action in (("unmet", "보완"), ("unknown", "확인")):
        for item in sorted(checks, key=lambda c: c["kind"] != "required"):
            if item["result"] == result:
                steps.append(dict(order=len(steps) + 1, action=action, name=item["name"]))
    return steps


def _pick_certificates(checks, profile):
    """요건에 적힌 자격증을 먼저, 부족한 기술과 관련된 자격증을 다음으로 고른다."""
    owned = " / ".join(profile.get("certificates") or [])
    todo = [c for c in checks if c["result"] != "met"]
    names = [n for c in todo for n in find_certificates(f"{c['name']} {c['evidence']}")]
    names += [n for c in todo if c["result"] == "unmet" for n in related_certificates(c["name"])]
    return [n for n in dict.fromkeys(names) if n not in find_certificates(owned)][:MAX_CERTIFICATES]


def _basic_answer(steps):
    lines = []
    for s in steps:
        todo = "먼저 보완해 보세요." if s["action"] == "보완" else "관련 경험이나 자격이 있는지 알려 주세요."
        lines.append(f"{s['order']}. {s['name']}: {todo}")
    return "\n".join(lines)


def _advice(client, steps, checks, profile):
    """모델이 쓴 조언. 실패하거나 날짜를 지어내면 기본 문장을 쓴다."""
    basic = _basic_answer(steps)
    if client is None:
        return basic
    kinds = {c["name"]: "필수" if c["kind"] == "required" else "우대" for c in checks}
    data = dict(steps=[dict(s, kind=kinds[s["name"]]) for s in steps],
                profile={k: profile[k] for k in ("major", "career", "skills", "certificates", "projects")
                         if profile.get(k)})
    try:
        response = client.responses.create(
            model=os.getenv("LLM_MODEL", "gpt-4o-mini"), instructions=ADVICE_RULES,
            input=json.dumps(data, ensure_ascii=False), store=False)
        text = response.output_text.strip()
    except Exception as error:  # 모델 장애가 나도 준비 순서는 보여준다
        print(f"[조언 생성 실패] {type(error).__name__}")
        return basic
    return basic if not text or re.search(r"20\d\d|\d{1,2}월\s*\d{1,2}일", text) else text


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
    steps = _make_steps(checks)
    if not steps:
        return dict(out, answer="현재 확인된 보완 항목이 없습니다. 지원 전에 공고 원문을 한 번 더 확인하세요.")
    client = client or _default_client()
    certificates = [row for name in _pick_certificates(checks, profile)
                    for row in get_schedules(name)]
    return dict(out, answer=_advice(client, steps, checks, profile), steps=steps, certificates=certificates)
