"""실제 브라우저나 외부 API 없이 저장 응답과 대화 전환이 겹치는 경우를 검증한다."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from agent.analysis import make_reply
from frontend import chat, history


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
