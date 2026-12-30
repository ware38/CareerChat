"""API 키 없이 실행: python -m unittest tests.test_dialog -v"""
import unittest
from contextlib import redirect_stdout
from functools import partial
from io import StringIO

from agent.analysis import ASK_CAREER, analyze_skills as analyze_job
from agent.dialog import Dialog, notice, picked_number
from frontend.sample_backend import analyze_skills, chat


def roadmap(analysis, profile):
    return dict(status=analysis["status"], answer="계획", steps=[], certificates=[])


class DialogTest(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def analyze(job_id, profile):
            self.calls.append((job_id, list(profile["skills"])))
            return analyze_skills(job_id, profile)

        self.dialog = Dialog(chat, analyze, roadmap)

    def test_순서_읽기(self):
        cases = {"두 번째 공고는?": 2, "첫번째": 1, "3번 공고": 3, "2번째": 2,
                 "2번": 2, "2번으로 바꿔줘": 2, "2번 지원 조건 분석해줘": 2, "2번 분석": 2,
                 "2번 로드맵": 2, "SQL 3번 틀렸어": None, "면접은 3번": None, "안녕": None}
        self.assertEqual({k: picked_number(k) for k in cases}, cases)

    def test_compare_then_switch_to_another_recommendation(self):
        self.dialog.jobs = [
            dict(posting_job_id=n, company=f"회사{n}", role="개발자", excerpt=f"요건{n}", similarity=.6)
            for n in (101, 201, 301)
        ]
        self.dialog.profile["skills"] = ["Java"]
        self.dialog.search_career = "신입"
        def analyze(job_id, profile):
            self.assertEqual(profile["career"], "신입")
            self.calls.append(job_id)
            rate = {101: None, 201: 0., 301: .5}[job_id]
            return dict(notice("평가", "ok"), fit=dict(rate=rate, summary=f"적합도 {rate}", items=[]))
        self.dialog.analyze = analyze
        turn = self.dialog.ask("1번 공고랑 2번 공고 중 어디가 나한테 더 잘 맞아?")
        self.assertIn("보류", turn["reply"]["answer"])
        self.assertEqual(self.calls, [101, 201])
        self.assertIsNone(self.dialog.job_id)
        self.assertEqual(turn["job_numbers"], [1, 2])
        better = self.dialog.ask("3번과 2번을 비교해줘")
        self.assertIn("3번의 직무적합도가 더 높아요", better["reply"]["answer"])
        self.assertEqual(better["job_numbers"], [3, 2])
        why = self.dialog.ask("그럼 2번은? 왜 추천했어?")
        self.assertEqual(why["job_numbers"], [2])
        self.assertIn("회사201", why["reply"]["answer"])
        self.assertEqual(why["reply"]["sources"][0]["excerpt"], "요건201")
        self.assertEqual(self.dialog.job_id, 201)
        self.assertEqual(len(self.dialog.jobs), 3)
        self.assertEqual(self.dialog.ask("1번과 9번 비교해줘")["reply"]["status"], "no_data")
        self.assertEqual(self.dialog.job_id, 201)
        self.assertEqual(picked_number("1번 공고 말고 3번"), 3)
        self.assertIsNone(picked_number("면접 2번은 봤어"))

    def test_compare_without_profile_or_jobs(self):
        question = "1번이랑 2번 비교해줘"
        self.assertIn("먼저 공고", self.dialog.ask(question)["reply"]["answer"])
        self.dialog.ask("공고 추천해줘")
        answer = self.dialog.ask(question)["reply"]["answer"]
        self.assertIn("보유 기술", answer)
        self.assertNotIn("0%", answer)
        self.assertEqual(self.calls, [])

    def test_다른_번호의_분석을_요청하면_이전_공고를_쓰지_않는다(self):
        self.dialog.ask("공고 추천해줘")
        self.dialog.ask("1번 공고", action="analyze")
        self.dialog.chat = lambda *_: dict(notice("", "ok"), action="analyze")
        self.dialog.ask("2번 공고 지원 조건 분석해줘")
        turn = self.dialog.ask("아까 1번 다시 분석해줘")
        self.assertEqual(turn["reply"]["sources"][0]["posting_job_id"], 101)
        for invalid in ("0번 공고", "4번 분석", "9번 다시 분석해줘", "100번"):
            self.assertIn("3개", self.dialog.ask(invalid)["reply"]["answer"])
        self.assertEqual(self.dialog.job_id, 101)
        self.assertEqual(self.calls, [(101, []), (201, []), (101, [])])

    def test_공고_번호와_지원_횟수를_구별한다(self):
        for message in ("4번 지원 조건", "4번에 지원해도 될까?", "4번 지원하고 싶어요",
                        "4번 다시 분석해서 알려줘", "4번 분석하고 로드맵도 보여줘"):
            self.assertEqual(picked_number(message), 4, message)
        for message in ("여러 회사에 4번 지원했어요", "4번 지원한 적 있어요", "면접을 4번 준비했어"):
            self.assertIsNone(picked_number(message), message)

    def test_조사가_붙은_번호로_분석과_로드맵_대상을_바꾼다(self):
        self.dialog.ask("공고 추천해줘")
        for question in ("1번의 지원조건 분석해줘", "1번이랑 내 스펙 비교해줘", "1번에 지원해도 될까?",
                         "1번 회사의 로드맵 부탁해", "첫 번째의 우대 조건을 알려줘",
                         "1번 먼저 준비 로드맵 알려줘", "1번에서 내가 부족한 점은?", "첫 번째는 어때?"):
            with self.subTest(question=question):
                self.dialog.ask("2번째 공고", action="analyze")
                action = "roadmap" if "로드맵" in question else "analyze"
                self.dialog.chat = lambda *_: dict(notice("", "ok"), action=action)
                turn = self.dialog.ask(question)
                self.assertEqual(self.calls[-1][0], 101)
                self.assertEqual(self.dialog.job_id, 101)
                self.assertEqual(turn["plan"] is not None, action == "roadmap")

    def test_프로젝트_순서와_횟수는_선택을_바꾸지_않는다(self):
        self.dialog.ask("공고 추천해줘")
        self.dialog.chat = lambda *_: notice("알겠습니다.", "ok")
        for message in ("두 번째 프로젝트 얘기할게", "2번째 면접 준비 중이야", "SQL 3번 틀렸어", "면접 2번"):
            with self.subTest(message=message):
                self.dialog.ask("1번", action="analyze")
                self.dialog.ask(message)
                self.assertEqual(self.dialog.job_id, 101)

    def test_빈_프로필로_카드를_분석하면_요건은_보여주고_점수는_생략한다(self):
        job = dict(posting_job_id=101, company="예시 기업", role="개발자", requirements=[
            dict(kind="required", name="SQL", evidence="SQL 필수", applies_to="공통"),
        ])
        d = Dialog(chat, partial(analyze_job, job=job, include_fit=True), roadmap)
        d.ask("공고 추천해줘")
        reply = d.ask("1번", action="analyze")["reply"]
        self.assertEqual(reply["checks"][0]["result"], "unknown")
        self.assertIn("개발자", reply["answer"])
        self.assertNotIn("0%", reply["answer"])
        self.assertIn("보유 기술", reply["answer"])
        d.profile["skills"] = ["Java"]
        self.assertIn("직무적합도 0%", d.ask("1번", action="analyze")["reply"]["answer"])

    def test_대화_복원_후_전형에_답하면_원래_요청을_재개한다(self):
        from frontend.history import empty, restore, snapshot

        job = dict(posting_job_id=201, role="개발자", requirements=[
            dict(kind="required", name="SQL", evidence="SQL 필수", applies_to="신입"),
            dict(kind="required", name="Java", evidence="Java 필수", applies_to="경력"),
        ])
        for action, answer, expected in [("analyze", "경력입니다", "Java"), ("roadmap", "신입", "SQL")]:
            with self.subTest(action=action):
                d = Dialog(chat, partial(analyze_job, job=job, include_fit=True), roadmap)
                d.ask("공고 추천해줘")
                self.assertEqual(d.ask("2번", action=action)["reply"]["answer"], ASK_CAREER)
                book = empty()
                snapshot(book, d)
                restore(d, book)
                turn = d.ask(answer)
                self.assertEqual(turn["reply"]["sources"][0]["posting_job_id"], 201)
                self.assertEqual([c["name"] for c in turn["reply"]["checks"]], [expected])
                self.assertEqual(turn["plan"] is not None, action == "roadmap")
                self.assertEqual(d.profile["career"], answer[:2])

    def test_전형_대신_새_질문을_하면_이전_요청을_재개하지_않는다(self):
        self.dialog.ask("공고 추천해줘")
        self.dialog.analyze = lambda *_: notice(ASK_CAREER, "ok")
        self.dialog.ask("1번 공고", action="roadmap")
        self.dialog.ask("신입 공고 다시 추천해줘")
        self.assertIsNone(self.dialog.job_id)
        self.assertIsNone(self.dialog.profile["career"])
        self.assertIsNone(self.dialog.ask("신입")["plan"])

    def test_추천에서_분석과_로드맵까지_이어진다(self):
        self.dialog.ask("신입 공고 추천해줘")
        turn = self.dialog.ask("두 번째 공고에서 내가 충족하는 조건은 뭐야?")
        self.assertEqual(turn["reply"]["sources"][0]["posting_job_id"], 201)
        # 한글 서수도 숫자 번호처럼 분석을 바로 호출한다. 로드맵은 같은 공고로 다시 평가한다.
        self.assertEqual(self.calls, [(201, [])])
        self.calls.clear()
        turn = self.dialog.ask("그럼 뭘 먼저 준비해야 해? 자격증 일정도 알려줘")
        self.assertEqual((self.calls, turn["plan"]["answer"]), ([(201, [])], "계획"))

    def test_좁힌_목록의_두_번째를_가리킨다(self):
        self.dialog.ask("공고 추천해줘")
        self.dialog.ask("부산으로 좁혀줘")
        self.assertIn("1개", self.dialog.ask("두 번째는?")["reply"]["answer"])
        self.dialog.ask("첫 번째는 뭘 준비해야 해?")
        self.assertEqual(self.calls, [(301, [])])

    def test_프로필을_바꾸면_다시_분석한다(self):
        self.dialog.ask("공고 추천해줘")
        self.dialog.ask("첫 번째 공고 준비는?")
        self.dialog.profile = dict(self.dialog.profile, skills=["SQL"])
        self.dialog.ask("뭐부터 준비할까?")
        self.assertEqual(self.calls, [(101, []), (101, ["SQL"])])

    def test_새로_찾으면_이전_선택을_지운다(self):
        self.dialog.ask("공고 추천해줘")
        self.dialog.ask("첫 번째 조건은?")
        self.dialog.ask("다른 공고 찾아줘")
        self.assertIsNone(self.dialog.job_id)
        self.assertEqual(self.dialog.ask("뭐부터 준비할까?")["reply"]["status"], "no_data")

    def test_선택한_뒤_새_목록이_나오면_그_목록에서_고른다(self):
        """'보여줘'처럼 찾는 말로 알아듣지 못한 질문에도 B가 새 목록을 줄 수 있다."""
        def fake(message, profile, job_id=None):
            return chat("부산", profile) if "보여줘" in message else chat(message, profile, job_id)
        dialog = Dialog(fake, analyze_skills, roadmap)
        dialog.ask("공고 추천해줘")
        dialog.ask("두 번째 조건은?")
        dialog.ask("부산 공고 보여줘")
        self.assertEqual(dialog.ask("첫 번째 조건은?")["reply"]["sources"][0]["posting_job_id"], 301)

    def test_목록이_없는_답변은_추천_목록을_지우지_않는다(self):
        self.dialog.ask("공고 추천해줘")
        self.dialog.chat = lambda *_: notice("프로필에 반영했어요.", "ok")
        self.dialog.ask("나 SQL 할 줄 알아")
        self.assertEqual(len(self.dialog.jobs), 3)

    def test_상담_중에는_B가_답을_받는다(self):
        self.dialog.ask("공고 추천해줘")
        self.dialog.ask("첫 번째 조건은?")
        self.dialog.profile["_learning"] = {"stage": "check"}
        self.dialog.ask("준비한 적 없어요")
        self.assertEqual(self.calls, [])

    def test_전형을_되물으면_로드맵_대신_그_질문을_보여준다(self):
        self.dialog.ask("공고 추천해줘")
        self.dialog.analyze = lambda *_: notice("신입과 경력 중 어느 전형인가요?", "ok")
        turn = self.dialog.ask("첫 번째는 뭘 준비해야 해?")
        self.assertEqual((turn["reply"]["answer"], turn["plan"]), ("신입과 경력 중 어느 전형인가요?", None))

    def test_말로_목표를_정할_수_있다(self):
        self.dialog.ask("공고 추천해줘")
        self.dialog.ask("첫 번째 조건은?")
        turn = self.dialog.ask("목표를 90%로 올리려면?")
        self.assertEqual((self.dialog.goal, turn["plan"]["answer"]), (90, "계획"))
        self.dialog.reset()
        self.assertEqual(self.dialog.goal, 80)

    def test_바꾼_목표가_저장과_복원에_남는다(self):
        import json
        from frontend.history import empty, restore, snapshot
        self.dialog.ask("공고 추천해줘")
        book = empty()
        snapshot(book, self.dialog)
        self.dialog.goal = 95
        snapshot(book, self.dialog)
        self.dialog.reset()
        restore(self.dialog, json.loads(json.dumps(book)))
        self.assertEqual((self.dialog.goal, len(book["chats"])), (95, 1))

    def test_새_대화는_모두_지운다(self):
        self.dialog.ask("공고 추천해줘")
        self.dialog.profile = dict(self.dialog.profile, skills=["SQL"])
        self.dialog.reset()
        self.assertEqual((self.dialog.jobs, self.dialog.job_id, self.dialog.turns, self.dialog.profile["skills"]),
                         ([], None, [], []))

    def test_장애마다_안내가_다르고_비밀값을_숨긴다(self):
        answers = set()
        for module in ("psycopg.errors", "openai", "builtins"):
            error = type("Broken", (Exception,), {"__module__": module})("password=secret")

            def broken(*_, error=error):
                raise error
            with redirect_stdout(StringIO()) as log:
                reply = Dialog(broken, broken, roadmap).ask("공고 추천해줘")["reply"]
            self.assertEqual(reply["status"], "error")
            self.assertNotIn("secret", reply["answer"] + log.getvalue())
            answers.add(reply["answer"])
        self.assertEqual(len(answers), 3)


if __name__ == "__main__":
    unittest.main()
