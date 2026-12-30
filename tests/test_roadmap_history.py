"""활동을 고른 뒤 후속 질문을 보내거나 대화를 다시 열어도 당시 로드맵을 유지한다."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from agent.analysis import make_reply
from agent.dialog import Dialog
from agent.programs import HEADER
from frontend import chat, goal, history


def roadmap_turn():
    job = dict(company="예시 기업", role="백엔드", posting_job_id=1)
    answer = "개발 프로젝트를 준비해 보세요." + HEADER + "중복 과정 안내"
    reply = make_reply("ok", answer, [job])
    return dict(message="목표 직무적합도를 80%로 설정하고 준비 로드맵을 만들어줘",
                reply=reply, analysis=reply, profile={}, plan=dict(certificates=[]))


class RoadmapHistoryTest(unittest.TestCase):
    def setUp(self):
        dialog = Dialog(None, None, None)
        dialog.turns.append(roadmap_turn())
        self.book = history.empty()
        self.writes = 0
        history.snapshot(self.book, dialog)
        self.enterContext(patch.object(history, "storage", self.storage))
        self.enterContext(patch.object(chat, "load_backend", return_value=(self.ask, None, True)))
        steps = [dict(kind=kind, title="시스템 구축", rows=[], info="", url=None)
                 for kind in ("교육", "프로젝트")]
        self.plan = self.enterContext(patch.object(goal, "make_plan", return_value=dict(
            before=25, items=[("DBMS", 50), ("시스템 구축", 0)], steps=steps, others=[])))
        self.after = self.enterContext(patch.object(goal, "after", side_effect=self.calculate))

    def ask(self, message, profile, job_id):
        profile["projects"] = ["새 프로젝트"]
        return make_reply("ok", "다시 분석했습니다.")

    def calculate(self, checks, profile, picked, assess):
        score = 50 * len(picked)
        return [("DBMS", 50), ("시스템 구축", score)], (50 + score) / 2

    def storage(self, *, data, **kwargs):
        if data and data["op"] == "read":
            return SimpleNamespace(response={"id": data["id"], "value": json.dumps(self.book)})
        if data:
            self.writes += 1
            self.book = json.loads(data["value"])
            return SimpleNamespace(response={"id": data["id"], "ok": True})
        return SimpleNamespace(response=None)

    def open_app(self):
        return AppTest.from_string("from frontend.chat import main\nmain()").run()

    def test_goal_and_activities_survive_immediate_refresh_without_another_message(self):
        app = self.open_app()
        app.slider[0].set_value(90).run()
        app = self.open_app()
        self.assertEqual(app.slider[0].value, 90)
        app.checkbox[1].uncheck().run()
        app = self.open_app()
        self.assertFalse(app.exception)
        self.assertEqual([c.value for c in app.checkbox], [True, False])
        self.assertEqual([v.value for v in app.metric], ["25%", "50%", "90%"])
        self.assertEqual(self.writes, 3)  # 첫 화면, 목표 변경, 활동 해제

    def test_chat_and_change_on_same_run_are_saved_together(self):
        app = self.open_app()
        app.checkbox[1].uncheck()
        app.chat_input[0].set_value("다시 분석해 줘").run()
        self.assertFalse(app.exception)
        turns = self.book["chats"][self.book["active"]]["turns"]
        self.assertEqual(turns[0]["goal_view"]["reached"], 50)
        self.assertEqual(turns[1]["message"], "다시 분석해 줘")
        self.assertEqual(self.writes, 2)

    def test_old_goal_keeps_selected_activities_and_scores_after_reanalysis(self):
        app = self.open_app()
        self.assertFalse(app.exception)
        self.assertEqual([v.value for v in app.metric], ["25%", "75%", "80%"])
        app.slider[0].set_value(90).run()
        app.checkbox[1].uncheck().run()
        self.assertEqual([v.value for v in app.metric], ["25%", "50%", "90%"])
        self.plan.reset_mock()
        self.after.reset_mock()
        app.chat_input[0].set_value("프로젝트를 추가했어. 다시 분석해 줘").run()
        for view in (app, self.open_app()):
            self.assertFalse(view.exception)
            self.assertTrue(view.slider[0].disabled)
            self.assertTrue(all(c.disabled for c in view.checkbox))
            self.assertEqual([c.value for c in view.checkbox], [True, False])
            self.assertEqual([v.value for v in view.metric], ["25%", "50%", "90%"])
            self.assertIn("다시 분석했습니다.", [v.value for v in view.markdown])
            self.assertFalse(any("중복 과정 안내" in v.value for v in view.markdown))
        self.plan.assert_not_called()
        self.after.assert_not_called()

    def test_legacy_history_does_not_guess_a_previous_selection(self):
        record = self.book["chats"][self.book["active"]]
        record["turns"][0]["analysis"]["fit"] = {"summary": "직무적합도 25%"}
        record["turns"].append(roadmap_turn())
        app = self.open_app()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.slider), 1)
        self.assertFalse(app.slider[0].disabled)
        self.assertTrue(any("직무적합도 25%" in v.value for v in app.markdown))
        self.assertTrue(any("저장되지 않았어요" in v.value for v in app.caption))
        self.plan.assert_called_once()
