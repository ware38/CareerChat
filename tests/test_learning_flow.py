"""통합 화면에서 입문 상담과 공고 버튼을 함께 쓰는 흐름. 외부 요청 없음."""
import unittest
from functools import partial
from unittest.mock import patch

from agent.analysis import ASK_CAREER, analyze_skills, make_reply
from agent.chat import chat
from agent.dialog import Dialog


class LearningFlowTest(unittest.TestCase):
    def setUp(self):
        self.jobs = [
            dict(posting_job_id=i, role=role, company="예시", excerpt="SQL 필수")
            for i, role in [(10, "데이터 분석"), (20, "DBA")]
        ]
        self.req = dict(kind="required", name="SQL", evidence="SQL 필수", applies_to="공통")
        self.enterContext(patch("rag.jobs.search_jobs", return_value=self.jobs))
        self.enterContext(patch("rag.jobs.get_job_detail", side_effect=lambda job_id: dict(
            next(row for row in self.jobs if row["posting_job_id"] == job_id), requirements=[self.req])))
        self.enterContext(patch("agent.chat.get_client"))
        self.model = self.enterContext(patch("agent.chat._chat", return_value=make_reply("ok", "통계 결과")))
        self.plan = self.enterContext(patch("agent.roadmap.build_roadmap", return_value=dict(
            status="ok", answer="SQL 기초 학습", certificates=[{"name": "SQLD"}],
            steps=[dict(order=1, action="보완", name="SQL")])))
        self.dialog = Dialog(partial(chat, delegate_actions=True),
                             partial(analyze_skills, include_fit=True), self.plan)
        self.dialog.profile["_learning"] = dict(stage="criteria")
        self.dialog.ask("아무거나")
        self.assertEqual(self.dialog.jobs, self.jobs)

    def test_analysis_button_does_not_trap_the_next_question(self):
        turn = self.dialog.ask("2번째 공고에서 내가 충족하는 조건은 뭐야?", action="analyze")
        self.assertEqual(turn["reply"]["sources"][0]["posting_job_id"], 20)
        self.assertEqual(self.dialog.ask("SQL 언급 통계 보여줘")["reply"]["answer"], "통계 결과")
        self.model.assert_called_once()

    def test_restored_selection_does_not_treat_statistics_as_a_choice(self):
        # 수정 전 저장된 대화는 포지션 ID와 선택 대기 상태가 함께 남아 있을 수 있다.
        self.dialog.job_id = 20
        answer = self.dialog.ask("SQL 언급 통계 보여줘")["reply"]["answer"]
        self.assertEqual(answer, "통계 결과")
        self.assertNotIn("_learning", self.dialog.profile)

    def test_role_containing_statistics_is_still_selectable(self):
        self.jobs[0]["role"] = "통계 분석가"
        self.dialog.ask("통계 분석가")
        self.assertEqual(self.dialog.job_id, 10)
        self.model.assert_not_called()

    def test_typed_roadmap_request_and_button_select_the_same_position(self):
        self.model.return_value = dict(make_reply("ok", ""), action="roadmap")
        turn = self.dialog.ask("2번 공고 준비 로드맵 알려줘")
        self.assertEqual(turn["analysis"]["sources"][0]["posting_job_id"], 20)
        self.assertEqual(turn["plan"]["certificates"], [{"name": "SQLD"}])
        self.assertNotIn("_learning", self.dialog.profile)

    def test_roadmap_button_and_career_answer_resume_selected_job(self):
        self.req["applies_to"] = "신입"
        turn = self.dialog.ask("2번째 공고의 준비 로드맵을 알려줘", action="roadmap")
        self.assertEqual(turn["reply"]["answer"], ASK_CAREER)
        self.assertIsNotNone(self.dialog.ask("신입 전형")["plan"])
        self.assertEqual(self.plan.call_args.args[0]["sources"][0]["posting_job_id"], 20)
        self.assertEqual(self.dialog.ask("SQL 언급 통계 보여줘")["reply"]["answer"], "통계 결과")

    def test_track_answer_after_selecting_by_role_keeps_the_numbered_list(self):
        self.req["applies_to"] = "신입"
        self.assertEqual(self.dialog.ask("DBA")["reply"]["answer"], ASK_CAREER)
        self.assertIn("SQL 필수", self.dialog.ask("신입 전형")["reply"]["answer"])
        self.assertEqual(self.dialog.job_id, 20)
        self.assertEqual(self.dialog.jobs, self.jobs)
        self.model.assert_not_called()

    def test_completed_learning_plan_includes_schedule_and_practice_time(self):
        self.dialog.ask("2번 공고")
        self.dialog.ask("아니요")
        turn = self.dialog.ask("주 2시간")
        self.assertIn("주 2시간", turn["reply"]["answer"])
        self.assertEqual(turn["plan"]["certificates"], [{"name": "SQLD"}])
        self.assertEqual(turn["analysis"]["sources"][0]["posting_job_id"], 20)
        self.assertEqual(turn["analysis"]["checks"][0]["result"], "unmet")
        self.assertNotIn("plan", turn["reply"])
        self.plan.assert_called_once()

    def test_direct_roadmap_keeps_confirmed_answers_only_for_the_selected_job(self):
        self.dialog.ask("2번")
        self.dialog.ask("아니요")
        turn = self.dialog.ask("이 공고의 준비 로드맵을 알려줘", action="roadmap")
        self.assertEqual(turn["analysis"]["checks"][0]["result"], "unmet")
        self.assertEqual(self.dialog.ask("SQL 통계")["reply"]["answer"], "통계 결과")
        other = self.dialog.ask("1번 공고", action="analyze")
        self.assertEqual(other["reply"]["checks"][0]["result"], "unknown")
