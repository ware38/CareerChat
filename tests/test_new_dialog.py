"""실제 브라우저나 외부 API 없이 저장 응답과 대화 전환이 겹치는 경우를 검증한다."""
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from agent.analysis import make_reply
from agent.dialog import Dialog
from frontend import chat, history, resume


class NewDialogTest(unittest.TestCase):
    def setUp(self):
        self.interrupt = False
        self.response = None
        self.sent = []

        def storage(*, data, **kwargs):
            if data and data["op"] == "read":
                book = history.empty()
                book["profile"]["major"] = "컴퓨터공학"
                return SimpleNamespace(response={"id": data["id"], "value": json.dumps(book)})
            if self.interrupt:
                # 새 대화 클릭과 동시에 이전 저장 응답이 본문을 다시 실행시키는 상황
                self.interrupt = False
                st.rerun()
            return SimpleNamespace(response=self.response)

        def ask(message, profile, job_id):
            self.sent.append(message)
            profile["projects"] = ["API를 개발했어"]
            return make_reply("ok", "분석 완료")

        self.enterContext(patch.object(history, "storage", storage))
        self.enterContext(patch.object(chat, "load_backend", return_value=(ask, None, True)))
        self.app = AppTest.from_string("from frontend.chat import main\nmain()").run()
        self.app.chat_input[0].set_value("내 프로젝트 분석").run()
        self.assertFalse(self.app.exception)
        self.state = self.app.session_state
        self.old = self.state["book"]["active"]
        self.waiting = self.state["storage_request"]["id"]

    def test_one_click_survives_rerun_and_late_save(self):
        self.interrupt = True
        self.response = {"id": self.waiting, "ok": True}
        self.app.button(key="new_chat").click().run()
        self.assertFalse(self.app.exception)
        self.assertFalse(self.interrupt)
        dialog = self.state["common_dialog"]
        self.assertEqual(dialog.turns, [])
        self.assertEqual(dialog.profile["major"], "컴퓨터공학")
        self.assertEqual(dialog.profile["projects"], [])
        request = self.state["storage_request"]
        self.assertIn(self.waiting, request["previous"])
        book = json.loads(request["value"])
        self.assertIsNone(book["active"])
        self.assertEqual(book["chats"][self.old]["turns"][0]["reply"]["answer"], "분석 완료")
        self.response = {"id": request["id"], "ok": True}
        self.app.run()
        self.assertIsNone(self.state["storage_request"])
        self.app.button(key=f"open-{self.old}").click().run()
        self.assertEqual(dialog.profile["projects"], ["API를 개발했어"])
        self.assertEqual(dialog.turns[0]["message"], "내 프로젝트 분석")

    def test_pending_action_and_previous_input_do_not_restart_old_chat(self):
        self.state["pending"] = ("이전 공고 분석 요청", "analyze")
        self.app.chat_input[0].set_value("이전 입력")
        self.app.button(key="new_chat").click().run()
        self.assertFalse(self.app.exception)
        self.assertEqual(self.state["common_dialog"].turns, [])
        self.assertNotIn("pending", self.state)
        self.app.chat_input[0].set_value("두 번째 질문").run()
        self.assertEqual(self.sent, ["내 프로젝트 분석", "두 번째 질문"])
        self.assertNotEqual(self.old, self.state["book"]["active"])
        self.assertEqual(len(self.state["book"]["chats"]), 2)


class ResumeSwitchTest(unittest.TestCase):
    def setUp(self):
        old = Dialog(None, None, None)
        old.profile.update(major="국문학", career="경력", experience_years=5, gpa=3.8,
                           skills=["Java"], projects=["Java로 서버를 개발했어"], _search={"ids": [88]})
        old.turns.append(dict(message="추천해 줘", reply=make_reply("ok", "응답"), plan=None))
        old.jobs, old.job_id, old.goal, old.search_career = [{"posting_job_id": 88}], 88, 95, "경력"
        self.book = history.empty()
        history.snapshot(self.book, old, save_profile=True)
        self.previous = deepcopy(self.book)
        row = dict(type="강의", name="데이터베이스", skills=["SQL"], months=None, output=False)
        self.found = dict(major=None, career="신입", gpa=None, gpa_scale=None, evidence=[row])
        self.enterContext(patch.object(history, "storage", self.storage))
        self.enterContext(patch.object(chat, "load_backend", return_value=(None, None, True)))
        self.enterContext(patch.object(resume, "_default_client", return_value=object()))
        self.enterContext(patch.object(resume.resume, "extract", return_value=self.found))
        self.app = AppTest.from_string("from frontend.resume import main\nmain()").run()

    def storage(self, *, data, **kwargs):
        if not data:
            return SimpleNamespace(response=None)
        if data["op"] == "write":
            self.book = json.loads(data["value"])
        return SimpleNamespace(response=dict(id=data["id"], value=json.dumps(self.book), ok=True))

    def click(self, label):
        next(button for button in self.app.button if button.label == label).click().run()
        self.assertFalse(self.app.exception)

    def test_new_document_starts_fresh_without_rewriting_old_chat(self):
        self.app.text_area[0].set_value("신입 지원자 이력서입니다. 데이터베이스 SQL 강의를 수강했어요.")
        self.click("이력 찾기")
        self.assertEqual(self.book, self.previous)
        self.click("프로필에 저장")
        self.assertEqual(self.app.text_area[0].value, "")
        self.assertIsNone(self.book["active"])
        self.assertEqual(self.book["chats"], self.previous["chats"])
        app = AppTest.from_string("from frontend.chat import main\nmain()").run()
        dialog = app.session_state.common_dialog
        self.assertEqual((dialog.turns, dialog.jobs, dialog.job_id, dialog.search_career, dialog.goal),
                         ([], [], None, None, 80))
        self.assertEqual(dialog.profile["skills"], ["SQL"])
        self.assertEqual(dialog.profile["experience_years"], 0)
        self.assertIsNone(dialog.profile["major"])
        self.assertIsNone(dialog.profile["gpa"])
        self.assertNotIn("_search", dialog.profile)
        self.assertEqual(resume.resume.spoken(dialog.profile), [])
        app.session_state.resume_rows = self.found["evidence"]
        app.session_state.resume_basic = {"career": "신입"}
        app.button(key="open-" + self.previous["active"]).click().run()
        self.assertFalse(app.exception)
        self.assertNotIn("resume_rows", app.session_state)
        self.assertNotIn("resume_basic", app.session_state)
        self.assertEqual((dialog.profile["skills"], dialog.job_id, dialog.goal), (["Java"], 88, 95))
        app.button(key="new_chat").click().run()
        self.assertEqual(dialog.profile["skills"], ["SQL"])

    def test_table_only_edit_keeps_conversation_and_spoken_projects(self):
        with patch.object(st, "data_editor", return_value=resume.to_table(self.found["evidence"])):
            self.click("프로필에 저장")
        self.assertEqual(self.book["active"], self.previous["active"])
        dialog = self.app.session_state.common_dialog
        self.assertEqual((dialog.job_id, dialog.goal, dialog.search_career), (88, 95, "경력"))
        self.assertEqual(dialog.profile["skills"], ["SQL", "Java"])
        self.assertEqual(resume.resume.spoken(dialog.profile), ["Java로 서버를 개발했어"])

    def test_empty_result_cannot_replace_saved_profile(self):
        self.found.update(evidence=[], career=None)
        self.app.text_area[0].set_value("새 이력서에서 유효한 이력을 찾을 수 없어요.")
        self.click("이력 찾기")
        self.click("프로필에 저장")
        self.assertTrue(self.app.error)
        self.assertEqual(self.book, self.previous)

    def test_ambiguous_sources_are_not_silently_sent(self):
        with patch.object(st, "file_uploader", return_value=object()):
            self.app.text_area[0].set_value("저장되지 않은 이력서가 하나 더 있습니다.")
            self.click("이력 찾기")
        self.assertIn("한 가지만", self.app.error[0].value)
        self.assertEqual(self.book, self.previous)
