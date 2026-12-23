import unittest
from pathlib import Path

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


@unittest.skipUnless(DB.is_file(),"로컬 시연 자료가 필요합니다.")
class DemoTest(unittest.TestCase):
    def test_interactions(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"frontend/recommendation.py"),default_timeout=15).run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.button),4)
        app.selectbox[0].select("클라우드 교육과정과 협업 경험").run()
        self.assertIn("클라우드 SE",next(x.value for x in app.markdown if 'class="job"' in x.value))
        self.assertFalse(any("CKA" in x.value for x in app.markdown))
        app.button[0].click().run()
        self.assertEqual(app.session_state["selected_job"]["role"],"클라우드 SE")
        self.assertNotIn("posting_job_id",app.session_state)
        app.sidebar.radio[1].set_value("경력").run()
        self.assertTrue(any("CKA" in x.value for x in app.markdown))
        app.sidebar.selectbox[1].select("계약직").run()
        self.assertEqual(len(app.button),1)
        app.sidebar.checkbox[0].check().run()
        self.assertTrue(app.info)
        self.assertNotIn("selected_job",app.session_state)
        self.assertFalse(app.exception)
