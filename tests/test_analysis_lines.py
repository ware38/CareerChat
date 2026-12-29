"""공고 안의 개행이 분석 화면에서 독립된 문장으로 남지 않아야 한다."""
import unittest

from agent.analysis import analyze_skills
from frontend.chat import _analysis_body


MSA = ("MSA(Microservice\nArchitecture)\r\n환경에서\n서비스\n간\n호출\t구조와 "
       "장애 전파를 고려해\n설계하고 운영해 보신 분")
LINE = "MSA(Microservice Architecture) 환경에서 서비스 간 호출 구조와 장애 전파를 고려해 설계하고 운영해 보신 분"


class AnalysisLinesTest(unittest.TestCase):
    def setUp(self):
        req = dict(name=MSA, evidence=MSA, kind="required", applies_to="공통")
        job = dict(role="백엔드\n개발자", posting_job_id=407, requirements=[req])
        self.reply = analyze_skills(407, {"skills": ["Java"]}, job=job, include_fit=True)

    def test_summary_preserves_raw_evidence_and_markdown_sections(self):
        self.assertEqual(self.reply["sources"][0]["excerpt"], MSA)
        self.assertEqual(self.reply["checks"][0]["evidence"], MSA)
        self.assertEqual(self.reply["checks"][0]["name"], MSA)
        self.assertEqual(self.reply["fit"]["check_notes"], [""])
        answer = self.reply["answer"]
        self.assertIn(f"\n\n- {LINE} · ", answer)
        self.assertIn(f"필수 · 확인 필요: {LINE}", answer.splitlines())
        body = _analysis_body(self.reply, self.reply["fit"]["check_notes"])
        self.assertEqual(body.count("Architecture)"), 1)
        self.assertTrue(body.endswith("확인 필요 1건"))

    def test_saved_multiline_text_is_folded_before_removing_duplicate_sections(self):
        note = "운영\n기간을 확인해 주세요"
        old = (f"백엔드\n개발자 지원 요건을 비교했습니다.\n- {MSA} · 0점\n\n"
               f"필수 요건 충족률 0% · 확인 필요 8건\n필수 · 확인 필요: Java / {MSA}\n"
               f"필수 · 추가 확인: {note}\n다음 안내")
        self.reply["answer"] = old
        body = _analysis_body(self.reply, [note])
        self.assertEqual(body, f"- {LINE} · 0점\n\n필수 요건 충족률 0% · 확인 필요 8건\n다음 안내")
        self.assertEqual(self.reply["answer"], old)

    def test_saved_turn_without_notes_keeps_the_full_detail(self):
        self.reply["answer"] = self.reply["answer"].replace(LINE, MSA)
        body = _analysis_body(self.reply, None)
        self.assertIn(f"필수 · 확인 필요: {LINE}", body.splitlines())

    def test_other_messages_are_not_reformatted(self):
        self.reply["answer"] = "지원 요건을 확인해 볼까요?\n\n- 신입\n- 경력"
        self.assertIsNone(_analysis_body(self.reply, [""]))
