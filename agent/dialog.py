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
WHY = re.compile(r"왜\s*(?:이\s*공고를?\s*)?추천|추천(?:한)?\s*(?:이유|근거)")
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
        if re.match(r"(?:공고\s*)?(?:말고|대신|빼고|제외)", tail):
            continue
        prefix = message[:found.start()].strip()
        short = (not prefix or prefix in ("그럼", "그러면", "이번엔") or prefix.endswith(("말고", "대신"))) and (
            re.fullmatch(r"(?:이요|요|으로|[은는]요?)?[.!?]?", tail)
            or re.match(r"[은는을를]?\s*[?.]?\s*(?:왜\s*추천|추천\s*(?:이유|근거)|보여\s*줘)", tail))
        if short or JOB_REQUEST.match(tail):
            return int(found[1]) if found[1] else ORDER[found[2]]
    return None


def _comparison_numbers(message):
    """나란히 지목한 공고만 비교한다. '면접 2번', '1번 말고 2번'은 제외한다."""
    if not re.search(r"비교|차이|더\s*(?:잘|맞|나|좋|적합|유리)|중\s*(?:어디|어느|뭐)", message):
        return []
    found = list(NUMBER.finditer(message))
    if len(found) < 2 or not all(re.fullmatch(r"\s*(?:공고\s*)?(?:과|와|랑|이랑|하고|,|/|vs\.?)\s*",
                                             message[a.end():b.start()], re.I)
                                for a, b in zip(found, found[1:])):
        return []
    return [int(m[1]) if m[1] else ORDER[m[2]] for m in found]


def _analysis_focus(message):
    """선택 공고에 대한 단일 질문만 바로 처리한다. 경험 추가나 복합 요청은 챗봇에 맡긴다."""
    text = "".join(message.split()).rstrip(".!?~")
    text = re.sub(r"^(?:방금|아까)?(?:추천한|추천해준|선택한)?(?:\d+번(?:째)?|[첫두세네]번째|다섯번째|이|그)?공고(?:에서|에|의)?"
                  r"(?:지원하려면)?(?:내가|제가)?", "", text)
    if re.fullmatch(r"(?:내가|제가)?충족(?:하는|한)(?:조건|요건)(?:은|이|을)?(?:뭐야|뭔가요|알려줘|뭐예요)?", text):
        return "met"
    if re.fullmatch(r"(?:어떤)?(?:역량|기술|부분)(?:을|를)?보완해야(?:해|할까|하나요|할까요|해요)", text):
        return "gaps"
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
            reply = turn["reply"]
            if reply["sources"] and not reply["checks"] and self.jobs != reply["sources"]:
                # 단일 상세나 비교 결과는 새 목록이 아니다. 저장된 화면에서도 원래 번호를 쓴다.
                indices = {job["posting_job_id"]: n for n, job in enumerate(self.jobs, 1)}
                numbers = [indices.get(row.get("posting_job_id")) for row in reply["sources"]]
                if all(numbers):
                    turn["job_numbers"] = numbers
        except Exception as error:
            print(f"[대화 오류] {type(error).__name__}")
            turn.update(reply=failure(error), analysis=None, plan=None)
        self.turns.append(turn)
        return turn

    def _answer(self, message, turn, action):
        pair = _comparison_numbers(message) if not action else []
        number = picked_number(message)
        if pair or number is not None:
            if not self.jobs:
                return notice("먼저 공고를 추천받아 주세요. 예: 서울에서 일할 신입 공고를 찾아줘")
            if any(not 1 <= n <= len(self.jobs) for n in pair or [number]):
                return notice(f"지금 목록에는 공고가 {len(self.jobs)}개 있어요. 그 안에서 골라 주세요.")
            if pair:
                if len(set(pair)) != 2 or len(pair) != 2:
                    return notice("비교할 공고 두 개를 서로 다른 번호로 골라 주세요.")
                return self._compare(pair)
            self.job_id = self.jobs[number - 1]["posting_job_id"]
        if (not action and WHY.search(message) and self.jobs
                and (number is not None or re.match(r"^(?:그럼\s*)?(?:(?:이|그)\s*공고[는을를]?\s*)?(?:왜|추천)", message.strip()))):
            if self.job_id is None and len(self.jobs) == 1:
                self.job_id = self.jobs[0]["posting_job_id"]
            for index, row in enumerate(self.jobs, 1):
                if row["posting_job_id"] == self.job_id:
                    return self._reason(index, row)
            return notice("추천 이유가 궁금한 공고 번호를 알려 주세요.")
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
        focus = _analysis_focus(message) if self.job_id is not None else None
        if focus and not action:
            action = "analyze"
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
            elif analysis.get("fit"):
                if analysis["fit"].get("check_notes"):
                    turn["check_notes"] = analysis["fit"]["check_notes"]
                if focus:
                    from agent.analysis import focused_summary
                    reply["answer"] = focused_summary(analysis, focus)
            return reply
        turn["analysis"], turn["profile"] = analysis, deepcopy({
            k: v for k, v in profile.items() if not k.startswith("_") or k == "_learning"})  # 상담에서 확인한 답도 같은 점수를 내는 데 쓴다
        plan = self.roadmap(analysis, {k: v for k, v in profile.items() if not k.startswith("_")})
        turn["plan"] = plan
        return dict(reply, status=plan["status"], answer=plan["answer"])

    def _reason(self, number, row):
        """직전 검색에서 실제로 반환한 요건과 조건을 근거로 설명한다."""
        from agent.analysis import make_reply
        from agent.search_context import previous_search

        scope, _ = previous_search(self.profile)
        filters = scope.get("filters", {})
        terms = [filters.get(k) for k in ("location", "career", "employment_type")]
        lines = [f"{number}번 {row['company']} · {row['role']}"]
        if any(terms):
            lines.append(" · ".join(str(t) for t in terms if t) + " 조건으로 찾은 공고예요.")
        if row.get("excerpt"):
            lines.append("아래 카드에서 추천 당시 검색에 쓰인 요건을 확인할 수 있어요.")
        if row.get("similarity") is not None:
            lines.append(f"검색어와 요건의 유사도는 {row['similarity']:.3f}예요. 직무적합도는 필수 역량별로 따로 계산해요.")
        return make_reply("ok", "\n\n".join(lines), [row])

    def _compare(self, numbers):
        """동일한 프로필로 두 공고를 평가하고 산정 보류와 0점을 구분한다."""
        from agent.analysis import make_reply

        rows = [self.jobs[n - 1] for n in numbers]
        profile = dict(self.profile, career=self.search_career) if self.search_career else self.profile
        lines, scores = [], []
        for number, row in zip(numbers, rows):
            title = f"{number}번 {row['company']} · {row['role']}"
            line = " · ".join(str(row[k]) for k in ("location", "career", "employment_type") if row.get(k))
            if has_fit_evidence(profile):
                result = self.analyze(row["posting_job_id"], profile)
                if result["status"] != "ok":
                    return notice(f"{title} — {result['answer']}", result["status"])
                fit = result.get("fit") or {}
                line = fit.get("summary") or result["answer"]
                scores.append(fit.get("rate"))
                gap = next((item["name"] for item in fit.get("items", []) if item["score"] == 0), None)
                if gap:
                    line += f" · 확인할 역량은 {gap}"
            lines.append(f"**{title}**\n\n{line}")
        if not scores:
            lines.append(FIT_GUIDE)
        elif None in scores:
            lines.append("점수를 계산할 수 없는 공고가 있어 두 공고의 순위 판단은 보류했어요.")
        elif scores[0] == scores[1]:
            lines.append("현재 이력으로 계산한 두 공고의 직무적합도는 같아요.")
        else:
            winner = numbers[scores.index(max(scores))]
            lines.append(f"현재 이력 기준으로 {winner}번의 직무적합도가 더 높아요.")
        self.job_id = None
        lines.append("이어서 분석할 공고 번호를 골라 주세요.")
        return make_reply("ok", "\n\n".join(lines), rows)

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
