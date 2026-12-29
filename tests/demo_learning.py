"""B 입문 상담 터미널 시연. python -m tests.demo_learning [--live]"""
import argparse
import sys
from contextlib import nullcontext
from types import ModuleType
from unittest.mock import patch

from agent.chat import chat
from tests.test_chat import SOURCE


def sample_modules():
    """공통 화면, 공고 DB, 일정 조회가 없어도 같은 v3 경계로 연습한다."""
    jobs = ModuleType("rag.jobs")
    roadmap = ModuleType("agent.roadmap")
    rows = [
        (SOURCE, "SQL"),
        (dict(SOURCE, posting_job_id=73, role="마케팅", excerpt="콘텐츠 기획 경험 필수"), "콘텐츠 기획 경험"),
        (dict(SOURCE, posting_job_id=99, role="웹 개발", excerpt="JavaScript 활용 필수"), "JavaScript"),
    ]

    def search_jobs(query, filters=None, top_k=5, *, profile=None, semantic=True):
        # 시연용 고정 순서. 필수 조건만 적용하고 벡터 검색은 생략한다.
        print(f"[조회] 필터 {filters or {}} / 검색어 {query or '없음'}")
        return [row for row, _ in rows if all(
            row[k] == v for k, v in (filters or {}).items() if k != "role"
        )][:top_k]

    def get_job_detail(posting_job_id):
        for row, name in rows:
            if row["posting_job_id"] == posting_job_id:
                detail = row.copy()
                evidence = detail.pop("excerpt")
                detail["requirements"] = [dict(kind="required", name=name, evidence=evidence,
                                               applies_to="공통", keywords=[])]
                return detail

    def build_roadmap(analysis, profile):
        steps = [dict(order=1, action="보완", name=c["name"])
                 for c in analysis["checks"] if c["result"] == "unmet"]
        return dict(status="ok", answer="예시 공고에서 확인한 보완 항목입니다.",
                    steps=steps, certificates=[])

    jobs.search_jobs = search_jobs
    jobs.get_job_detail = get_job_detail
    roadmap.build_roadmap = build_roadmap
    return {"rag.jobs": jobs, "agent.roadmap": roadmap}


def run(live):
    print("입문 상담 테스트 · 가상 공고 3건 · 모의 로드맵")
    if live:
        print("실제 OpenAI 호출(유료) · 예: 서울에서만 일할 수 있고 정규직이면 좋겠어요. 준비한 게 없어서 공부부터 하고 싶어요.")
        initial = {}
    else:
        print("오프라인 · 서울 필수, 정규직 선호가 미리 입력돼 있어요. ‘나 일하고 싶어’부터 시작하세요.")
        initial = {"required_filters": {"location": "서울"}, "preferences": {"employment_type": ["정규직"]}}
    profile = initial.copy()
    print("‘초기화’로 다시 시작하고 ‘종료’로 끝낼 수 있어요.")
    while True:
        try:
            message = input("\n나 > ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if message == "종료":
            break
        if message == "초기화":
            profile = initial.copy()
            print("새 대화를 시작했어요.")
            continue
        reply = chat(message, profile)
        if not live and reply["status"] == "error":
            print("오프라인에서는 ‘나 일하고 싶어’ → ‘공부’ → ‘1번 공고’ 순서로 입력해 주세요.")
            continue
        print("상담사 >", reply["answer"])
        for item in reply["checks"]:
            print(f"  {item['name']} → {item['result']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="질문 해석에 실제 OpenAI 사용 (과금)")
    args = parser.parse_args()
    model = nullcontext() if args.live else patch("agent.chat.get_client", side_effect=RuntimeError("offline"))
    with patch.dict(sys.modules, sample_modules()), model:
        run(args.live)


if __name__ == "__main__":
    main()
