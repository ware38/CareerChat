"""C 담당. 한 번의 상담에서 기억할 것(프로필·추천 목록·선택한 포지션)과 질문 처리 순서.

화면 코드와 나눠 두어 Streamlit 없이 테스트한다.
"""
import re
from copy import deepcopy


EMPTY_PROFILE = dict(major=None, gpa=None, gpa_scale=None, career=None, experience_years=None,
                     skills=[], certificates=[], projects=[], evidence=[], preferences={})
TARGET = re.compile(r"목표\D{0,12}(\d{2,3})\s*(?:%|퍼센트|프로|점)")
ORDER = {"첫": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}


def picked_number(message):
    """번호만 답하거나 공고를 지칭할 때만 선택한다. 'SQL 3번 틀렸어'는 횟수다."""
    short = re.fullmatch(r"\s*(-?\d+)\s*번(?:이요|요|으로)?[.!?]?\s*", message)
    if short:
        return int(short[1])
    found = re.search(
        r"(첫|두|세|네|다섯)\s*번째|(?<!\d)(-?\d+)\s*번\s*"
        r"(?:째|공고|지원|분석|로드맵|준비|조건|선택|으로\s*(?:바꿔|변경))", message)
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
        self.profile, self.jobs, self.job_id, self.turns = deepcopy(EMPTY_PROFILE), [], None, []
        self.search_career, self.goal = None, 80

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
        if number is not None:
            if not self.jobs:
                return notice("먼저 공고를 추천받아 주세요. 예: 서울에서 일할 신입 공고를 찾아줘")
            if not 1 <= number <= len(self.jobs):
                return notice(f"지금 목록에는 공고가 {len(self.jobs)}개 있어요. 그 안에서 골라 주세요.")
            self.job_id = self.jobs[number - 1]["posting_job_id"]
        # 직전 질문에 대한 짧은 전형 답만 처리한다. 다른 요청은 평소처럼 챗봇에 넘긴다.
        if not action and self.turns and self.turns[-1].get("awaiting_career"):
            track = re.fullmatch(r"(신입|경력)(?:직)?(?:전형)?(?:으로요?|이야|입니다|이요|이에요|요)?[.!]?",
                                 "".join(message.split()))
            if track:
                self.profile["career"] = track[1]
                action = self.turns[-1]["awaiting_career"]
        target = TARGET.search(message)
        if target:
            self.goal = min(100, max(50, round(int(target[1]) / 5) * 5))
            action = action or (self.job_id and "roadmap")
        if not action:
            reply = self.chat(message, self.profile, self.job_id)
            action = reply.pop("action", None)
            if not action:
                if "references" in reply:
                    turn["references"] = reply.pop("references")
                    return reply
                self._remember(reply)
                return reply

        if self.job_id is None:
            return notice("먼저 추천 목록에서 공고를 골라 주세요.")
        profile = self.profile
        if self.search_career:
            profile = dict(profile, career=self.search_career)
        analysis = self.analyze(self.job_id, profile)
        reply = {k: v for k, v in analysis.items() if k != "fit"}
        if analysis["status"] == "ok" and not analysis["checks"]:
            from agent.analysis import ASK_CAREER
            if analysis["answer"] == ASK_CAREER:
                # 대화 기록을 다시 열어도 공고 번호와 함께 요청을 복원한다.
                turn["awaiting_career"] = action
        if action == "analyze" or analysis["status"] != "ok" or not analysis["checks"]:
            return reply
        turn["analysis"], turn["profile"] = analysis, deepcopy({k: v for k, v in profile.items() if not k.startswith("_")})
        plan = self.roadmap(analysis, {k: v for k, v in profile.items() if not k.startswith("_")})
        turn["plan"] = plan
        return dict(reply, status=plan["status"], answer=plan["answer"])

    def _remember(self, reply):
        """화면에 새 목록이 나왔으면 순서와 서버 ID를, 한 건을 분석했으면 그 포지션을 기억한다."""
        context = reply.pop("search_context", None)
        if context is not None:
            self.profile["_search"] = context
            self.job_id = None
            self.jobs = list(reply["sources"])
            self.search_career = reply.get("search_career")
            return
        ids = [s["posting_job_id"] for s in reply["sources"]]
        if len(ids) == 1 and reply["checks"]:
            self.job_id = ids[0]
        elif ids and ids != [self.job_id]:
            self.jobs, self.job_id = list(reply["sources"]), None
            self.search_career = reply.get("search_career")
            self.profile.pop("_search", None)
