import sqlite3
from unittest import TestCase
from unittest.mock import patch

from ingestion.jobkorea import company_type
from rag.conversation import Conversation
from rag.statistics import fill_sizes


def row(pid, size=None):
    return dict(posting_id=pid, company="㈜예제", company_size=size,
                role="Backend Developer", location="서울", employment_type="정규직",
                requirements=[dict(kind="required", keywords=["SQL", "sql"]),
                              dict(kind="preferred", keywords=["SQL", "Python"])])


class StatisticsTests(TestCase):
    @patch("rag.conversation.candidates")
    def test_counts_and_session(self, read):
        read.return_value = [row(1), row(2)]
        read.return_value[1]["requirements"] = []
        chat = Conversation("supabase")
        chat.selected = [17]
        chat.previous = [17, 21]
        result = chat.ask("신입 직무별 SQL 비율은?")
        read.assert_called_once_with("신입", "supabase", sizes=False)
        self.assertIn("백엔드 | 2 | SQL 1개(50.0%)", result["answer"])
        self.assertIn("Python 0개", chat.ask("백엔드 필수 Python 비율")["answer"])
        self.assertIn("Rust 0개", chat.ask("Rust 비율")["answer"])
        self.assertEqual(chat.selected, [17])
        self.assertEqual(chat.previous, [17, 21])
        self.assertEqual(chat.profile, {})

    @patch("rag.conversation.candidates")
    def test_size_coverage(self, read):
        read.return_value = [row(1), row(2, "중견기업"), row(3, "대기업 계열사·자회사")]
        chat = Conversation()
        result = chat.ask("기업 규모별 우대 역량 통계")["answer"]
        self.assertIn("미확인 1개 제외", result)
        self.assertIn("중견기업 | 1 | Python 1개(100.0%)", result)
        self.assertNotIn("계열사·자회사 |", chat.ask("대기업 통계")["answer"])
        read.return_value += [row(4, "벤처기업"), row(5, "외국계(외국 투자기업)")]
        foreign = chat.ask("외국계 기업 통계")["answer"]
        self.assertIn("외국계(외국 투자기업) | 1", foreign)
        self.assertNotIn("벤처기업 |", foreign)
        self.assertNotIn("중견기업 |", chat.ask("벤처기업 통계")["answer"])
        read.return_value.append(row(6,"국내 공공기관·공기업"))
        self.assertIn("국내 공공기관·공기업 | 1", chat.ask("공공기관 통계")["answer"])
        read.return_value = []
        self.assertIn("없어", chat.ask("기업 규모별 통계")["answer"])

    def test_only_explicit_company_size(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE documents(posting_id int, doc_type text, raw_text text)")
        db.executemany("INSERT INTO documents VALUES (?, 'posting', ?)", [
            (1, "㈜예제는 사원수 10명 규모의 중소기업입니다"),
            (2, "고객사는 사원수 200명 규모의 중견기업입니다"),
            (3, "㈜예제는 사원수 30명 규모의 중소기업입니다"),
            (3, "㈜예제는 사원수 300명 규모의 중견기업입니다")])
        rows = [row(1), row(2), row(3), row(4, "중견기업")]
        fill_sizes(db, rows)
        self.assertEqual([r["company_size"] for r in rows], ["중소기업", None, None, "중견기업"])
        value = '{"companyTypeName":"중소기업"}'
        self.assertEqual(company_type(value), "중소기업")
        self.assertIsNone(company_type(value + '{"companyTypeName":"대기업"}'))
