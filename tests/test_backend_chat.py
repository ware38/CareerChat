"""P0-4 검수본이 있는 환경에서만 실제 데이터로 추천을 재현한다."""
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from database.connection import init_demo
from ingestion.load import save_posting
from ingestion.publish_backend import batch
from rag.conversation import Conversation
from rag.jobs import _rows


@unittest.skipUnless(Path("data/private/backend_review.json").is_file()
                     and Path("data/private/p03").is_dir(), "P0-3 검수본 및 캐시 필요")
class BackendChatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sqlite3.connect(":memory:")
        cls.addClassCleanup(cls.db.close)
        cls.db.row_factory = sqlite3.Row
        init_demo(cls.db)
        model = "text-embedding-3-small"
        for data, vectors, query in batch(model).values():
            save_posting(data, vectors=vectors, model=model, connection=cls.db)
            cls.vector = model, query

    def setUp(self):
        def candidates(track, source, vector=None):
            return _rows(self.db, {"career": track}, vector=vector)
        self.enterContext(patch("rag.conversation.candidates", candidates))
        self.chat = Conversation("supabase")

    def ask(self, question):
        return self.chat.ask(question, online=False)

    def test_backend_alias_and_years(self):
        first = self.ask("서울 경력 5년 백엔드 정규직 추천")
        self.assertEqual(len(first["sources"]), 4)
        self.assertTrue(any("Backend Engineer" in r["title"] for r in first["sources"]))
        self.assertEqual(len(self.ask("경력 6년으로 변경")["sources"]), 5)
        self.assertEqual(len(self.ask("경력 3년으로 변경")["sources"]), 1)
        self.assertFalse(self.ask("인턴만 추천")["sources"])

    def test_skill_and_selection(self):
        result = self.ask("경력 5년 서울 백엔드 Kotlin, Kubernetes 보유 정규직 추천")
        self.assertIn("알라딘", result["sources"][0]["company"])
        reply = self.ask("첫 번째 공고에서 Kubernetes는 필수야 우대야?")
        self.assertEqual(reply["sources"][0]["id"], result["sources"][0]["id"])
        self.assertIn("**필수** · Kubernetes 환경", reply["answer"])
        self.assertIn("**우대** · Unit Test", reply["answer"])
        self.assertNotIn("**필수**", self.ask("Kubernetes 우대사항만")["answer"])

    def test_entry_requirement(self):
        result = self.ask("신입이고 개발 경험이 전혀 없어. 경기 백엔드 추천")
        self.assertEqual(len(result["sources"]), 1)
        self.assertIn("3년 이상", result["answer"])
        self.assertIn("충족하기 어려워요", result["answer"])
        self.assertFalse(self.ask("그중 서울만 보여줘")["sources"])

    def test_cached_vector_ranking(self):
        self.chat.vectors[(self.vector[0], "백엔드 개발 Kubernetes")] = self.vector
        hits, _, _ = self.chat.retrieve("서울 경력 5년 백엔드 정규직 추천",
            {"role":"Backend Developer", "topic":"백엔드 개발 Kubernetes"}, api=object())
        self.assertEqual(len(hits), 4)
        self.assertIn("알라딘", hits[0]["company"])
        self.assertGreater(hits[0]["best"]["similarity"], 0.6)
