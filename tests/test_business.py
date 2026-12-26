import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ingestion.business import stage
from ingestion.crawl import checkpoint
from ingestion.sections import sections
from rag.conversation import Conversation, offline_plan
from rag.occupations import business_role
from rag.profile import skill_key, update
from rag.statistics import group


class BusinessRoles(unittest.TestCase):
    def test_terms(self):
        for title, category in [("SNS 마케터", "마케팅"), ("세무회계 담당", "회계"),
                                ("HR 인턴", "인사"), ("SCM 기획", "물류"),
                                ("경영 지원팀", "경영지원"), ("그래픽 디자이너", "디자인")]:
            self.assertEqual(group(title), category)
            self.assertEqual(business_role(title), category)
        self.assertNotIn("role", offline_plan("전산회계 1급과 물류관리사 보유"))
        self.assertEqual(offline_plan("기술영업 추천")["role"], "기술영업")
        facts = {}
        update(facts, "전산세무 2급과 Excel 보유")
        self.assertEqual(facts, {"certificates": ["전산세무 2급"], "skills": ["Excel"]})
        self.assertEqual(skill_key("전산세무2급"), skill_key("전산세무 2급"))
        self.assertNotEqual(skill_key("전산세무1급"), skill_key("전산세무 2급"))
        update(facts, "엑셀은 빼줘")
        self.assertEqual(facts["skills"], [])
        self.assertEqual(offline_plan("회계 관련 자격증이 있어. 회계 공고 추천")["intent"], "search")

    @patch("rag.conversation.candidates")
    def test_role_and_statistics(self, read):
        read.return_value = [dict(posting_job_id=i, role=title, company="업체", location="서울",
            source_url="", employment_type="정규직", requirements=[dict(
                kind="preferred", evidence="전산세무 2급 우대", keywords=["전산세무 2급"])])
            for i,title in enumerate(["세무사무소 신입", "SNS 마케터"],1)]
        chat = Conversation("supabase")
        self.assertEqual([s["id"] for s in chat.ask("회계 신입 추천",online=False)["sources"]], [1])
        self.assertIn("전산세무 2급 1개",chat.ask("회계 전산세무 2급 비율",online=False)["answer"])
        self.assertEqual([s["id"] for s in chat.ask("마케팅 공고 추천",online=False)["sources"]], [2])

    def test_stage_excludes_it_and_duplicates(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("it_priority","it06","business01"):
                path = root / "raw" / folder
                path.mkdir(parents=True)
                files = ["1_x.json"] if folder == "it_priority" else ["1_x.json","1_y.json"]
                checkpoint(path / "queue.json", [dict(number="1",files=files,status="done")])
                checkpoint(path / "1_y.json", dict(source_posting_id="1", selected_source_position_id="y",
                    is_closed=False, raw_text="자격요건\n경력 무관", position=dict(role="영업",
                    source_position_id="y", employment_type="정규직", location="서울")))
            self.assertEqual(stage(root), {"영업":1})
            self.assertEqual(stage(root), {"영업":1})

    def test_section_boundary(self):
        parts = list(sections("우대사항\n엑셀 활용\n이런 기술이 필요해요\nERP\n근무형태\n정규직"))
        self.assertEqual(parts[0][2].strip(), "엑셀 활용")

    @patch("rag.conversation.candidates")
    def test_domain_does_not_override_job(self, read):
        read.return_value = [dict(posting_job_id=i, role=title, company="회사", location="서울",
            source_url="", employment_type="정규직", requirements=[dict(
                kind="required", evidence="ERP 활용",keywords=["ERP"])])
            for i,title in enumerate(["백엔드 개발자 (물류 시스템)", "물류센터 관리"],1)]
        chat = Conversation("supabase")
        self.assertEqual(group(read.return_value[0]["role"]), "백엔드")
        self.assertEqual([s["id"] for s in chat.ask("물류 추천",online=False)["sources"]], [2])
        self.assertIn("대상 1개 포지션", chat.ask("물류 ERP 비율",online=False)["answer"])
