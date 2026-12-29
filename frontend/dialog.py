"""C 담당. 한 번의 상담에서 기억할 것(프로필·추천 목록·선택한 포지션)과 질문 처리 순서.

화면 코드와 나눠 두어 Streamlit 없이 테스트한다.
"""
import re

from rag.regions import simple_search

EMPTY_PROFILE = dict(major=None, gpa=None, gpa_scale=None, career=None, experience_years=None,
                     skills=[], certificates=[], projects=[], preferences={})
ORDER = {"첫": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}
SEARCH = re.compile(r"찾아|추천|검색|좁혀|다른\s*(?:공고|회사|직무)|목록")
ROADMAP = re.compile(r"로드맵|준비|공부해야|뭐부터|무엇부터|보완|(?:자격증|시험|접수)\s*일정|언제\s*접수")

ASKING = {"start", "career", "check", "hours"}  # B의 상담이 사용자의 답을 기다리는 단계


def picked_number(message):
    """'두 번째 공고', '2번 공고' → 2. 순서를 말하지 않았으면 None."""
    found = re.search(r"(첫|두|세|네|다섯)\s*번째|(?<!\d)(\d{1,2})\s*번(?:째|\s*공고)", message)
    if not found:
        return None
    return ORDER[found[1]] if found[1] else int(found[2])


def notice(answer, status="no_data"):
    return dict(status=status, answer=answer, sources=[], checks=[], stats=None)


def failure(error):
    """DB 장애와 모델 장애를 '검색 결과 없음'과 다른 말로 안내한다. 비밀값이 든 원문은 숨긴다."""
    module = type(error).__module__.split(".")[0]
    if module == "psycopg":
        return notice("공고 데이터베이스에 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.", "error")
    if module == "openai":
        return notice("AI 응답을 받지 못했어요. 잠시 뒤 다시 질문해 주세요.", "error")
    return notice("답변을 만드는 중 문제가 생겼어요. 다시 질문해 주세요.", "error")


class Dialog:
    """chat·analyze는 B의 함수, roadmap은 C의 build_roadmap을 받는다."""

    def __init__(self, chat, analyze, roadmap):
        self.chat, self.analyze, self.roadmap = chat, analyze, roadmap
        self.reset()

    def reset(self):
        """새 대화. 이전 상태를 모두 지운다."""
        self.profile, self.jobs, self.job_id, self.turns = dict(EMPTY_PROFILE), [], None, []
        self.search_career = None

    def ask(self, message, *, action=None):
        """질문 하나를 처리하고 화면에 그릴 한 차례(turn)를 돌려준다."""
        turn = dict(message=message, analysis=None, plan=None)
        try:
            turn["reply"] = self._answer(message, turn, action)
        except Exception as error:
            print(f"[대화 오류] {type(error).__name__}")
            turn.update(reply=failure(error), analysis=None, plan=None)
        self.turns.append(turn)
        return turn

    def _answer(self, message, turn, action):
        number = picked_number(message)
        if number:
            if not self.jobs:
                return notice("먼저 공고를 추천받아 주세요. 예: 서울에서 일할 신입 공고를 찾아줘")
            if not 1 <= number <= len(self.jobs):
                return notice(f"지금 목록에는 공고가 {len(self.jobs)}개 있어요. 그 안에서 골라 주세요.")
            self.job_id = self.jobs[number - 1]["posting_job_id"]
        elif SEARCH.search(message):
            self.job_id = None  # 새로 찾는 질문이면 이전 선택을 쓰지 않는다

        profile = self.profile
        if self.search_career and not profile.get("career"):
            profile = dict(profile, career=self.search_career)
        if action == "analyze" and self.job_id is not None:
            return self.analyze(self.job_id, profile)
        if not action and not number and not self.profile.get("_learning"):
            extra = self._extra_search(message, turn)
            if extra is not None:
                return extra

        # 상담 중인 답변("준비한 적 없어요" 등)과 공고를 찾기 전의 막연한 질문은 B의 상담에 맡긴다.
        counseling = self.profile.get("_learning", {}).get("stage") in ASKING or not (self.jobs or self.job_id)
        if action == "roadmap" or (ROADMAP.search(message) and not counseling and not (SEARCH.search(message) and self.job_id is None)):
            if self.job_id is None:
                return notice("어떤 공고를 준비할지 먼저 골라 주세요. 예: 두 번째 공고는 뭘 준비해야 해?")
            # 항상 지금의 포지션과 프로필로 다시 분석한다. 이전 분석은 재사용하지 않는다.
            turn["analysis"] = self.analyze(self.job_id, profile)
            if turn["analysis"]["status"] == "ok" and not turn["analysis"]["checks"]:
                return turn["analysis"]  # 전형을 되묻는 등 아직 비교할 요건이 없으면 B의 안내를 보여준다
            turn["plan"] = self.roadmap(turn["analysis"], profile)
            return dict(turn["analysis"], status=turn["plan"]["status"], answer=turn["plan"]["answer"])

        reply = self.chat(message, self.profile, self.job_id)
        self._remember(reply, message)
        return reply

    def _extra_search(self, message, turn):
        """추천 목록을 바꾸지 않고 직무별 통계와 참고용 발췌 자료를 조회한다."""
        from rag import statistics
        from rag.chat.intent import offline_plan, reference_role
        if statistics.requested(message) and re.search(r"별|순위|자주|많이|통계표|분포", message):
            from rag.jobs import candidates
            from rag.recommend import conditions
            plan = offline_plan(message)
            filters = conditions({k: plan[k] for k in ("role", "region", "employment", "track", "years") if k in plan})
            rows = candidates(filters, sizes=statistics.by_size(message))
            return notice(statistics.summarize(rows, message, filters), "ok")
        if self.job_id is not None or statistics.requested(message):
            return None
        role = reference_role(message, self.profile.pop("_reference_role", ""))
        if role:
            from rag.chat.answers import reference_reply
            from rag.skill_evidence import search_skill_evidence
            result = reference_reply(message, role, search_skill_evidence)
            if result:
                self.profile["_reference_role"] = role
                turn["references"] = result["sources"]
                return notice(result["answer"], "ok")
        return None

    def _remember(self, reply, message):
        """화면에 새 목록이 나왔으면 순서와 서버 ID를, 한 건을 분석했으면 그 포지션을 기억한다."""
        ids = [s["posting_job_id"] for s in reply["sources"]]
        if len(ids) == 1 and reply["checks"]:
            self.job_id = ids[0]
        elif ids and ids != [self.job_id]:
            self.jobs, self.job_id = list(reply["sources"]), None
            self.search_career = (simple_search(message) or {}).get("career")
        elif reply["status"] == "no_data" and self.job_id is None:
            self.jobs = []
