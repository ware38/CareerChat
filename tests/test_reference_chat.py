import unittest
from unittest.mock import patch

from psycopg import OperationalError

from rag.conversation import Conversation, reference_role


def sample(role, quote):
    return dict(grade="B", role=role, source_url="https://example.org/job",
                excerpts=[dict(header="우대사항", kind="preferred", evidence=quote)])


class ReferenceTests(unittest.TestCase):
    def test_excludes_decisions_and_specific_postings(self):
        for text in ("회계 역량으로 기업 추천해줘", "백엔드 지원 자격증 조건",
                     "2번 회계 공고 우대사항", "서울 백엔드 기술 스택", "그 공고 자격증은?"):
            self.assertFalse(reference_role(text, "회계"), text)

    @patch("rag.conversation.setting", return_value="test")
    @patch("rag.conversation.search_skill_evidence")
    def test_follow_up_and_separation(self, search, _):
        search.return_value = [sample("백엔드", "정보처리기사 자격증 보유"),
                               sample("회계", "운전면허 보유자"), sample("회계", "전산회계 자격증 보유")]
        chat = Conversation("supabase", selected=[17], previous=[17])
        self.assertEqual(len(chat.ask("회계 직무에 필요한 역량은?")["sources"]), 2)
        result = chat.ask("자격증은?")
        self.assertEqual([s["evidence"] for s in result["sources"]], ["전산회계 자격증 보유"])
        self.assertEqual(chat.selected, [17])
        self.assertEqual(chat.previous, [17])
        self.assertEqual(chat.history, [])
        self.assertFalse(chat.facts)

    @patch("rag.conversation.setting", return_value="test")
    @patch("rag.conversation.search_skill_evidence", side_effect=OperationalError())
    @patch("rag.conversation.client")
    def test_falls_back(self, client, search, _):
        client.return_value.__enter__.return_value.with_options.return_value.chat.completions.create.return_value.choices = []
        with patch.object(Conversation, "retrieve", return_value=([], False, "기존 검색")):
            chat = Conversation("supabase")
            self.assertEqual(chat.ask("무역 직무 역량은?")["answer"], "기존 검색")
            chat.ask("무역 직무 역량은?", online=False)
            search.assert_called_once()
