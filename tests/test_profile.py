from unittest import TestCase
from unittest.mock import patch

from rag.conversation import Conversation
from rag.profile import update


class ProfileTests(TestCase):
    def test_evidence(self):
        facts = {}
        update(facts, "SQLD가 없고 Python은 있어", ["SQLD", "SQL"])
        update(facts, "정보처리기사 준비 중")
        update(facts, "SQLD가 있어야 지원 가능해?", ["SQLD"])
        self.assertEqual(facts, {"skills": ["Python"]})
        update(facts, "SQLD 취득", ["SQL"])
        self.assertEqual(facts["skills"], ["Python"])
        self.assertEqual(facts["certificates"], ["SQLD"])

    @patch("rag.conversation.candidates")
    def test_selected_profile(self, read):
        read.return_value = [dict(company="테스트", source_url="", posting_job_id=71,
            role="웹 개발자", location="서울", employment_type="정규직",
            requirements=[dict(kind="required", evidence="SQL 경험", keywords=["SQL"])])]
        chat = Conversation("supabase")
        for text in ("소프트웨어 전공 신입이고 학점 3.7/4.5야. SQLD와 Python, SQL을 보유하고 있어. 공고 추천해줘",
                     "RAG 챗봇 프로젝트를 했어", "첫 번째 공고 우대사항은?", "학점은 3.8로 정정"):
            chat.ask(text, online=False)
        saved = chat.profile
        self.assertEqual(saved["major"], "소프트웨어")
        self.assertEqual(saved["projects"], ["RAG 챗봇"])
        self.assertEqual(saved["certificates"], ["SQLD"])
        self.assertEqual((saved["gpa"], saved["gpa_scale"]), (3.8, 4.5))
        chat.ask("SQLD는 빼줘", online=False)
        self.assertEqual(chat.selected, [71])
        self.assertEqual(saved["certificates"], ["SQLD"])
        self.assertNotIn("SQLD", chat.ask("내 프로필 보여줘", online=False)["answer"])
