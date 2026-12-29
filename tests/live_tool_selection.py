"""실제 OpenAI API로 도구 선택만 검사한다. 실행 시 질문당 한 번 과금된다.

저장소 루트에서 python -m tests.live_tool_selection 으로 직접 실행한다.
일반 unittest 탐색에는 포함되지 않으며 DB나 로드맵 함수는 호출하지 않는다.
"""
import sys
from unittest.mock import patch

from agent.analysis import make_reply
from agent.chat import chat
from agent.llm import MODEL


# 질문, 화면에서 직무를 선택했는지, 기대 함수, 기대 인자
CASES = [
    ("서울에서 SQL을 쓰는 신입 데이터 분석 공고 3개 찾아줘", False, "search_jobs",
     {"query": "", "skills": ["SQL"], "filters": {"role": "데이터 분석", "location": "서울", "career": "신입"}, "top_k": 3}),
    ("신입 공고를 보여줘", False, "search_jobs",
     {"query": "", "filters": {"career": "신입"}, "top_k": 5}),
    ("이 공고의 필수 조건이랑 우대 사항을 나눠서 보여줘", True, "get_job_detail", {}),
    ("이 직무는 어디에서 일하고 고용형태가 뭐야?", True, "get_job_detail", {}),
    ("신입 공고 중 SQL을 언급한 비율은 얼마야?", False, "get_skill_stats",
     {"skill": "SQL", "filters": {"career": "신입"}}),
    ("공공기관 전산직에서 Java를 요구하는 비율은 얼마나 돼?", False, "get_skill_stats",
     {"skill": "Java", "filters": {"company_size": "국내 공공기관·공기업", "role": "전산직"}}),
    ("이 공고에서 내가 충족하는 조건은 뭐야?", True, "analyze_skills", {}),
    ("내 프로필이랑 비교해서 부족한 역량을 알려줘", True, "analyze_skills", {}),
    ("이 공고에 맞춰 취업 준비 로드맵을 만들어 줘", True, "build_roadmap", {}),
    ("그럼 뭘 먼저 준비할까?", True, "build_roadmap", {}),
    ("내가 이 직무에 지원할 조건을 충족해?", False, None, {}),
    ("이 공고의 우대사항을 알려줘", False, None, {}),
]


def main():
    correct_tools = correct_args = 0
    print(f"모델 {MODEL} · 질문 {len(CASES)}개")
    for message, selected, expected, expected_args in CASES:
        # 모델과 인자 검증은 실제 코드를 사용하고 실행 직전에 멈춘다.
        with patch("agent.chat._execute", return_value=make_reply("ok", "")) as execute:
            reply = chat(message, {}, 42 if selected else None)
        if reply["status"] == "error":
            sys.exit(f"처리 오류로 중단: {reply['answer']}")

        name, args = execute.call_args.args[:2] if execute.called else (None, {})
        tool_ok = name == expected
        if expected is None:
            tool_ok = tool_ok and any(word in reply["answer"] for word in ("선택", "골라", "고르"))
        args_ok = tool_ok and args == expected_args
        correct_tools += tool_ok
        correct_args += args_ok
        print("통과" if args_ok else "불일치", message, "→", name, args or reply["answer"])
        if not args_ok:
            print("  기대", expected, expected_args)

    print(f"선택 및 되묻기 {correct_tools}/{len(CASES)}, 인자까지 일치 {correct_args}/{len(CASES)}")
    if correct_args != len(CASES):
        sys.exit(1)


if __name__ == "__main__":
    main()
