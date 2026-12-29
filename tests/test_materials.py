"""API 키 없이 실행: python -m unittest tests.test_materials -v"""
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from agent import materials
from agent.materials import MATERIALS, build, search
from agent.roadmap import build_roadmap


class FakeClient:
    """글자에 '리눅스/서버'가 있으면 한쪽, 없으면 다른 쪽을 가리키는 가짜 임베딩."""
    def __init__(self, fail=False):
        self.embeddings, self.responses, self.fail, self.prompts = self, NS(create=self.answer), fail, []

    def create(self, model, input):
        if self.fail:
            raise OSError
        rows = [NS(index=i, embedding=[1.0, 0.0] if "서버" in t else [0.0, 1.0]) for i, t in enumerate(input)]
        return NS(data=rows[::-1])  # 순서가 뒤바뀌어 와도 맞춰야 한다

    def answer(self, **kwargs):
        self.prompts.append(kwargs["input"])
        return NS(output_text='{"1": "할 일"}')


class MaterialsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "vectors.json"

    def titles(self, rows):
        return [m["title"] for _, m in rows]

    def test_자료_형식(self):
        self.assertEqual(len({m["url"] for m in MATERIALS}), len(MATERIALS))
        for m in MATERIALS:
            self.assertTrue(m["url"].startswith("https://") and m["topics"] and m["summary"])

    def test_주제어_검색은_비슷한_이름을_구별한다(self):
        found = search(["JavaScript", "Java", "용접"])
        self.assertEqual(self.titles(found["JavaScript"]), ["MDN 웹 개발 학습하기"])
        self.assertEqual(self.titles(found["Java"]), ["Dev.java 학습"])
        self.assertEqual(found["용접"], [])

    def test_이름이_달라도_의미로_찾는다(self):
        client = FakeClient()
        build(client, self.path)
        found = search(["서버 관리"], client, top_k=5, path=self.path)["서버 관리"]
        self.assertIn("Linux 명령줄 입문", self.titles(found))
        self.assertTrue(all("서버" in m["summary"] for _, m in found))

    def test_발표와_일반_협업에는_무관한_자료를_붙이지_않는다(self):
        # 가짜 임베딩은 '서버'가 없는 자료에 모두 유사도 1을 준다.
        client = FakeClient()
        build(client, self.path)
        names = ["제안서 작성 및 프레젠테이션 경험자", "제안서 작성 및 고객 제안 경험 보유자",
                 "여러 동료들과 적극적으로 소통하며 문제를 해결하고 협업할 수 있는 분",
                 "공공기관 IT 사업 수행 또는 엔지니어 실무 경험 보유자", "협업", "용접"]
        for model in (None, client):
            with self.subTest(embedding=bool(model)):
                found = search(names, model, top_k=len(MATERIALS), path=self.path)
                self.assertEqual(found, {name: [] for name in names})

    def test_명시된_도구와_같은_분야의_의미_검색은_유지한다(self):
        client = FakeClient()
        build(client, self.path)
        names = ["Git을 활용한 협업", "프레젠테이션을 위한 Excel 활용", "온라인 홍보 경험"]
        found = search(names, client, path=self.path)
        self.assertEqual([self.titles(found[n])[0] for n in names],
                         ["Pro Git 한국어판", "Excel 도움말 및 학습", "Google 디지털 마케팅 학습 안내"])

    def test_부적합한_학습_자료는_로드맵_조언과_링크에서_제외한다(self):
        client = FakeClient()
        build(client, self.path)
        name = "제안서 작성 및 프레젠테이션 경험자"
        check = dict(kind="preferred", name=name, evidence=name, result="unknown")
        data = dict(status="ok", answer="", sources=[{}], checks=[check], stats=None)
        with patch("agent.roadmap.search", side_effect=lambda names, api: search(names, api, path=self.path)):
            out = build_roadmap(data, {}, client=client)
        self.assertIsNone(json.loads(client.prompts[0])["steps"][0]["material"])
        self.assertIn(name, out["answer"])
        self.assertNotIn("참고 자료", out["answer"])

    def test_자격시험_링크는_해당_자격증이_명시될_때만_추천한다(self):
        client = FakeClient()
        build(client, self.path)
        found = search(["의사소통능력", "정보처리기사 우대", "SQLD 보유"], client, top_k=len(MATERIALS), path=self.path)
        for name, title in [("정보처리기사 우대", "정보처리기사 시험정보"), ("SQLD 보유", "SQLD 등 데이터 자격검정 안내")]:
            self.assertNotIn(title, self.titles(found["의사소통능력"]))
            self.assertIn(title, self.titles(found[name]))

    def test_경험_안내는_주제어가_맞을_때만_나온다(self):
        class Same(FakeClient):
            def create(self, model, input):
                return NS(data=[NS(index=i, embedding=[1.0, 0.0]) for i, _ in enumerate(input)])
        client = Same()
        build(client, self.path)
        found = search(["서버 운영 경험", "실무 경험"], client, top_k=20, path=self.path)
        self.assertNotIn("고용24 자기소개서 작성 가이드", self.titles(found["서버 운영 경험"]))
        self.assertEqual(self.titles(found["실무 경험"])[0], "고용24 자기소개서 작성 가이드")

    def test_프로그래밍_요건에_엑셀이나_다른_언어를_권하지_않는다(self):
        class Same(FakeClient):
            """모든 자료가 똑같이 가깝다고 답하는 가짜 임베딩."""
            def create(self, model, input):
                return NS(data=[NS(index=i, embedding=[1.0, 0.0]) for i, _ in enumerate(input)])
        build(Same(), self.path)
        found = search(["프로그래밍 언어 활용 능력", "C++ 개발 경험", "시스템 개발 경험", "Java 프로그래밍", "엑셀 활용"],
                       Same(), top_k=20, path=self.path)
        titles = {name: [m["title"] for _, m in rows] for name, rows in found.items()}
        self.assertEqual(titles["프로그래밍 언어 활용 능력"][0], "파이썬 자습서")
        self.assertEqual((titles["C++ 개발 경험"], titles["Java 프로그래밍"][0]), ([], "Dev.java 학습"))
        for name in ("프로그래밍 언어 활용 능력", "시스템 개발 경험"):
            self.assertFalse([t for t in titles[name] if "Excel" in t or "마케팅" in t])
        self.assertIn("Excel", titles["엑셀 활용"][0])

    def test_의미_검색이_놓친_말은_별칭으로_찾는다(self):
        found = search(["형상관리 도구 사용", "인프라 구축 및 운영", "캠페인 운영 경험", "데이터 추출 및 가공"])
        self.assertEqual([self.titles(r)[0].split()[0] for r in found.values()], ["Pro", "AWS", "Google", "pandas"])

    def test_자료가_바뀌면_옛_벡터를_쓰지_않는다(self):
        client = FakeClient()
        build(client, self.path)
        with patch.object(materials, "MATERIALS", MATERIALS[:-1]):
            self.assertEqual(search(["서버 관리"], client, path=self.path)["서버 관리"], [])

    def test_임베딩이_실패하면_주제어로_찾는다(self):
        build(FakeClient(), self.path)
        with redirect_stdout(StringIO()):
            found = search(["SQL"], FakeClient(fail=True), path=self.path)
        self.assertEqual(self.titles(found["SQL"]), ["PostgreSQL 튜토리얼"])

    def test_찾은_자료를_모델에_근거로_주고_링크를_붙인다(self):
        client = FakeClient()
        check = dict(kind="required", name="SQL", evidence="SQL 필수", result="unmet")
        data = dict(status="ok", answer="", sources=[{}], checks=[check], stats=None)
        with patch("agent.roadmap.get_schedules", return_value=[]):
            out = build_roadmap(data, {}, client=client)
        self.assertEqual(json.loads(client.prompts[0])["steps"][0]["material"]["title"], "PostgreSQL 튜토리얼")
        self.assertIn("(https://www.postgresql.org/docs/current/tutorial.html)", out["answer"])
        self.assertEqual(list(out), ["status", "answer", "steps", "certificates"])


if __name__ == "__main__":
    unittest.main()
