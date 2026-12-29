"""C 담당. 한 번의 상담에서 기억할 것(프로필·추천 목록·선택한 포지션)과 질문 처리 순서.

화면 코드와 나눠 두어 Streamlit 없이 테스트한다.
"""
import re
from copy import deepcopy

from agent.profile import FIT_GUIDE, has_fit_evidence


EMPTY_PROFILE = dict(major=None, gpa=None, gpa_scale=None, career=None, experience_years=None,
                     skills=[], certificates=[], projects=[], evidence=[], preferences={})
TARGET = re.compile(r"목표\D{0,12}(\d{2,3})\s*(?:%|퍼센트|프로|점)")
ORDER = {"첫": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}
NUMBER = re.compile(r"(?<!\d)(-?\d+)\s*번(?:\s*째)?|(?<![가-힣])(첫|두|세|네|다섯)\s*번째")
# '1번으로 다시 돌아가서 분석해줘'처럼 번호와 요청 사이의 조사·부사만 건너뛴다.
JOB_REQUEST = re.compile(
    r"(?:이랑|하고|에서|으로|의|에|은|는|과|와|이|가|을|를|도|로)?\s*"
    r"(?:(?:다시|먼저|좀(?:\s*더)?|자세히|돌아가서|맞춰서?|내가|제가)\s*){0,3}"
    r"(?:공고|회사|기업|포지션|직무|로드맵|조건|요건|우대|필수|적합|상세|비교|선택|바꿔|변경"
    # '4번 지원 조건'은 4번 공고, '4번 지원했어요'는 지원 횟수다.
    r"|(?:지원|준비|분석)(?!\s*(?:했|하였|해\s*(?:봤|본)|한\s*(?:적|경험)))"
    r"|원문|링크|어때|어떤가|부족|갖춰야|봐\s*줘"
    r"|(?:내|제)\s*(?:스펙|프로필|역량)|(?:뭘|무엇을|어떻게)\s*준비)"
)


def picked_number(message):
    """번호만 답하거나 번호 뒤에 공고 관련 표현이 올 때만 선택한다."""
    message = message.strip()
    for found in NUMBER.finditer(message):
        tail = message[found.end():].lstrip()
        short = found.start() == 0 and re.fullmatch(r"(?:이요|요|으로|은|는)?[.!?]?", tail)
        if short or JOB_REQUEST.match(tail):
            return int(found[1]) if found[1] else ORDER[found[2]]
    return None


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
            from agent.learning import career_reply
            track = career_reply(message)
            if track:
                self.profile["career"] = track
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
                # 입문 상담에서 이미 만든 계획과 일정을 그대로 표시한다.
                if "plan" in reply:
                    turn["plan"] = reply.pop("plan")
                    turn["analysis"] = reply
                return reply

        if self.job_id is None:
            return notice("먼저 추천 목록에서 공고를 골라 주세요.")
        if "_learning" in self.profile:
            from agent.learning import end_questions
            end_questions(self.profile, self.job_id)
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
        if analysis["status"] != "ok" or not analysis["checks"]:
            return reply
        if action == "analyze":
            # 화면에는 근거가 있을 때만 점수를 표시한다. 요건별 판정과 로드맵용 분석은 그대로 둔다.
            if (analysis.get("fit") and not has_fit_evidence(profile)
                    and not profile.get("_learning", {}).get("answers")):
                job = reply["sources"][0]
                title = " · ".join(s for s in (job.get("company"), job["role"]) if s)
                reply["answer"] = f"{title}\n\n{FIT_GUIDE}"
            elif (analysis.get("fit") or {}).get("check_notes"):
                turn["check_notes"] = analysis["fit"]["check_notes"]
            return reply
        turn["analysis"], turn["profile"] = analysis, deepcopy({
            k: v for k, v in profile.items() if not k.startswith("_") or k == "_learning"})  # 상담에서 확인한 답도 같은 점수를 내는 데 쓴다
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
        # 직무명으로 선택한 뒤 전형을 되물어도 원래 목록의 번호를 유지한다.
        learning_job = self.profile.get("_learning", {}).get("job_id")
        if len(ids) == 1 and (reply["checks"] or ids[0] == learning_job):
            self.job_id = ids[0]
        elif ids and ids != [self.job_id]:
            self.jobs, self.job_id = list(reply["sources"]), None
            self.search_career = reply.get("search_career")
            self.profile.pop("_search", None)
