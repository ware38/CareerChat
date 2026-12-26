import unittest
from pathlib import Path
from unittest.mock import patch

from rag.conversation import Conversation, evidence_answer, offline_plan, role_key
from rag.recommend import recommend
from ingestion.prototype import DB


class RankingTest(unittest.TestCase):
    def test_priority(self):
        profile = dict(skills=["SQL"], certificates=[], career="신입")
        rows = [dict(posting_job_id=i, employment_type="정규직", location=area,
                     requirements=[dict(similarity=sim, keywords=tags, evidence="원문")])
                for i, area, sim, tags in [(1, "부산 중구", .95, []), (2, "서울 송파구", .4, ["SQL"])]]
        self.assertEqual(recommend(rows,profile,region="서울")[0]["posting_job_id"],1)
        self.assertEqual(recommend(rows,profile,region="서울",priority="근무지")[0]["posting_job_id"],2)
        self.assertEqual(recommend(rows,profile,employment="인턴"),[])
        self.assertEqual(len(recommend(rows,profile,region="부산",strict=True)),1)


class ConversationTest(unittest.TestCase):
    def test_data_role_and_sql_skills(self):
        plan = offline_plan("SQLD와 SQL 보유한 신입 데이터엔지니어 추천")
        self.assertEqual(role_key(plan["role"]), role_key("Data Engineer"))
        self.assertEqual(set(plan["skills"]), {"SQLD", "SQL"})
        self.assertEqual(offline_plan("SQLD 보유")["skills"], ["SQLD"])
        self.assertEqual(role_key("데이터 분석가"), role_key("Data Analyst"))

    def test_certificate_must_be_supported_by_evidence(self):
        row = dict(company="회사", role="개발", location="서울", requirements=[
            dict(kind="required", evidence="SQL 활용", keywords=["SQL"]),
            dict(kind="preferred", evidence="자격증 보유자 우대", keywords=[])])
        def answer(text):
            return evidence_answer(text, [row], True, [])
        self.assertIn("확인할 수 없어요", answer("SQLD는 필수야?"))
        self.assertIn("**우대**", answer("자격증은 필수야?"))
        self.assertNotIn("SQL 활용", answer("자격증은 필수야?"))
        row["requirements"].append(dict(kind="required", evidence="SQLD 또는 SQLP", keywords=[]))
        self.assertIn("**필수** · SQLD 또는 SQLP", answer("sqld는 필수야?"))

    @patch("rag.conversation.candidates")
    def test_follow_up_uses_visible_order(self, read):
        read.return_value = [
            dict(posting_job_id=i, role=role, location=area, employment_type="정규직",
                 requirements=[dict(keywords=[], evidence="근거", kind="required")])
            for i,role,area in [(22,"SE","부산"),(41,"웹","서울"),(77,"DB","서울")]
        ]
        chat = Conversation()
        chat.retrieve("신입 추천",{"intent":"search"})
        chat.retrieve("그중 서울만 보여줘",{"intent":"detail","numbers":[2],"role":"웹"})
        self.assertEqual(chat.previous,[41,77])
        rows,_,_ = chat.retrieve("두 번째는?",{"intent":"search","region":"부산"})
        self.assertEqual(rows[0]["posting_job_id"],77)
        chat.retrieve("필수는?",{"intent":"detail","role":"DB"})
        self.assertEqual(chat.previous,[41,77])
        rows,_,_ = chat.retrieve("첫 번째는?",{})
        self.assertEqual(rows[0]["posting_job_id"],41)
        self.assertEqual(chat.filters["track"],"신입")
        self.assertFalse(chat.retrieve("울산만 보여줘",{})[0])
        self.assertFalse(chat.previous)


@unittest.skipUnless(DB.is_file(),"로컬 시연 자료가 필요합니다.")
class DemoTest(unittest.TestCase):
    def test_interactions(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"frontend/recommendation.py"),default_timeout=15).run()
        self.assertFalse(app.exception)
        app.toggle[0].set_value(False).run()
        def ask(q):
            app.chat_input[0].set_value(q).run()
            self.assertFalse(app.exception)
            return app.session_state["turns"][-1][1]

        self.assertEqual(len(ask("신입 공고 추천해줘")["sources"]),4)
        rows = ask("그중 서울만 보여줘")["sources"]
        self.assertEqual(len(rows),2)
        self.assertTrue(all("서울" in r["title"] for r in rows))
        reply = ask("두 번째 공고 우대사항은?")
        self.assertEqual(reply["sources"][0]["id"],rows[1]["id"])
        self.assertIn("우대",reply["answer"])
        self.assertNotIn("CKA",reply["answer"])
        self.assertEqual(ask("필수 조건은?")["sources"][0]["id"],rows[1]["id"])
        self.assertFalse(ask("3번은?")["sources"])
        self.assertEqual(ask("1번은?")["sources"][0]["id"],rows[0]["id"])
        self.assertEqual(len(app.session_state["turns"]),6)
        self.assertNotIn("posting_job_id",app.session_state)
        app.button[0].click().run()
        self.assertFalse(app.session_state["turns"])
        self.assertFalse(app.session_state["dialog"].previous)
        app.button(key="starter2").click().run()
        self.assertIn("클라우드 SE",app.session_state["turns"][0][1]["answer"])
        self.assertFalse(app.exception)
