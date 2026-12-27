"""API 키 없이 실행: python -m unittest tests.test_dialog -v"""
import unittest
from contextlib import redirect_stdout
from io import StringIO

from frontend.dialog import Dialog, picked_number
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
        cases = {"두 번째 공고는?": 2, "첫번째": 1, "3번 공고": 3, "2번째": 2, "SQL 3번 틀렸어": None, "안녕": None}
        self.assertEqual({k: picked_number(k) for k in cases}, cases)

    def test_추천에서_분석과_로드맵까지_이어진다(self):
        self.dialog.ask("신입 공고 추천해줘")
        turn = self.dialog.ask("두 번째 공고에서 내가 충족하는 조건은 뭐야?")
        self.assertEqual(turn["reply"]["sources"][0]["posting_job_id"], 201)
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
