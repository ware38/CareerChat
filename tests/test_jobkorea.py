import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from ingestion.batch import collect
import json
from types import SimpleNamespace
from unittest.mock import Mock
from ingestion.parse_job import analyze, reconcile
from datetime import datetime

from ingestion.jobkorea import identify, prepare, to_posting, KST, _location, _split_rows


class JobKoreaTest(unittest.TestCase):
    def setUp(self):
        self.page = dict(number="123", selected="abc", company="예시", title="공개채용",
                         positions={"abc": {"positionTitle": "개발(서울)",
                                            "overview": {"employmentTypes": ["PERMANENT"]}}},
                         rows=[["개발", "서버", "SQL 필수", "서울"], ["개발", "서버", "Java 필수", "부산"]],
                         period={"from": "2026-12-01T00:00:00+09:00", "to": "2027-01-10T01:00:00+09:00"},
                         status="POSTING")

    def test_region_from_workplace(self):
        attributes = [{"address":"대한민국 서울특별시 마포구 양화로 10"}]
        work = dict(locationAttributes=attributes)
        self.assertEqual(_location(work),"서울 마포구")
        self.assertEqual(_location(dict(workplace=work)),"서울 마포구")
        attributes.append({"fullAddress":"경기도 성남시 분당구 판교역로 235"})
        self.assertIsNone(_location(work))
        attributes.pop(0)
        self.assertEqual(_location(work),"경기 성남시 분당구")

    def test_open_ended(self):
        now = datetime(2026,12,24,tzinfo=KST)
        for end in (None,"2070-01-01T00:00:00+09:00"):
            self.page["period"]["to"] = end
            self.assertIsNone(prepare(self.page,now=now)["is_closed"])
            for flag in ("always","close_on_hire"):
                draft = prepare(dict(self.page,**{flag:True}),now=now)
                self.assertIsNone(draft["deadline"])
                self.assertIs(draft["is_closed"],False)
        page = dict(self.page,always=True,posted_until="2026-12-20T00:00:00+09:00")
        self.assertTrue(prepare(page,now=now)["is_closed"])
        self.assertTrue(prepare(dict(self.page,status="CLOSED",always=True),now=now)["is_closed"])
        self.assertIsNone(prepare(dict(self.page,always=True),now=datetime(2026,11,1,tzinfo=KST))["is_closed"])

    def test_split_shared_id(self):
        page = dict(self.page,legacy=True,titles=["기획/Backend Developer"])
        rows = [["Backend Developer (경력 3 ~ 15년)","서버","SQL",""],
                ["기획 (경력 5 ~ 10년)","기획서","PRD",""]]
        split = _split_rows(page,rows)
        self.assertEqual(split["positions"],_split_rows(page,rows[::-1])["positions"])
        self.assertEqual(split["count"],2)
        for pid in split["positions"]:
            draft = prepare(dict(split,selected=pid))
            self.assertEqual(draft["position"]["source_url"],draft["source_url"])
            self.assertEqual("SQL" in draft["raw_text"],"3 ~ 15년" in draft["raw_text"])
            self.assertNotEqual("SQL" in draft["raw_text"],"PRD" in draft["raw_text"])
        with self.assertRaises(ValueError):
            _split_rows(page,rows*2)

    def test_url(self):
        self.assertEqual(identify("https://www.jobkorea.co.kr/Recruit/GI_Read/123?sc=1&positionId=abc"),
                         ("123", "abc"))
        with self.assertRaises(ValueError):
            identify("https://example.org/Recruit/GI_Read/123")

    def test_batch(self):
        page = dict(self.page, count=2, titles=["개발(서울)", "개발(부산)"])
        page["positions"]["abc"]["positionId"] = "abc"
        catalog = dict(source_site="jobkorea", source_posting_id="123", company="예시",
                       jobs=[dict(source_position_id="def", position_title="개발(부산)",
                                  source_url="https://www.jobkorea.co.kr/Recruit/GI_Read/123?positionId=def")])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(collect(page, root)["missing_ids"], 1)
            rows = collect(page, root, catalog)["positions"]
            self.assertEqual([r["status"] for r in rows], ["unchanged", "created"])
            self.assertEqual(rows[1]["source"], "catalog")
            saved = (root / "123_abc.json").read_bytes()
            page["title"] = "새 공고명"
            self.assertEqual(collect(page, root)["positions"][0]["status"], "changed-review")
            self.assertEqual((root / "123_abc.json").read_bytes(), saved)
            with self.assertRaises(ValueError):
                collect(page, root, dict(catalog, company="다른 기업"))

    def test_select(self):
        draft = prepare(self.page, now=datetime(2026, 12, 23, tzinfo=KST))
        self.assertFalse(draft["is_closed"])
        self.assertNotIn("Java", draft["raw_text"])
        self.assertTrue(prepare(self.page, now=datetime(2027, 1, 11, tzinfo=KST))["is_closed"])
        parsed = to_posting(draft, lambda text: {"jobs": [{"requirements": [{"evidence": "SQL 필수"}]}]})
        self.assertEqual(parsed["jobs"][0]["source_position_id"], "abc")
        with self.assertRaises(ValueError):
            to_posting(draft, lambda text: {"jobs": [{"requirements": [{"evidence": "Java 필수"}]}]})

    def test_ambiguous(self):
        self.page["rows"].append(self.page["rows"][0])
        with self.assertRaises(ValueError):
            prepare(self.page)
        self.assertEqual(prepare(self.page, 1)["position"]["location"], "서울")

    def test_parser_handoff(self):
        draft = prepare(self.page)
        client = Mock()
        answers = [{"company": "예시", "role_names": ["개발"]},
                   {"role": "개발", "career": None, "location": None,
                    "employment_type": None, "experienced_min_years": None,
                    "experienced_max_years": None, "requirements": [
                        {"kind": "required", "name": "SQL", "evidence": "SQL 필수",
                         "applies_to": "공통", "keywords": ["SQL"]}]}]
        from schemas.posting_extraction import Job
        client.responses.create.return_value = SimpleNamespace(
            status="completed", output_text=json.dumps(answers[0]))
        client.responses.parse.return_value = SimpleNamespace(
            status="completed", output_parsed=Job.model_validate(answers[1]))
        job, = analyze(draft, client)["jobs"]
        self.assertEqual(job["employment_type"], "정규직")
        self.assertEqual(job["location"], "서울")
        self.assertEqual(job["requirements"][0]["keywords"], ["SQL"])

    def test_experience_and_alternatives(self):
        req = dict(name="SQLD", evidence="SQLD 등 관련 자격")
        job = dict(career="경력", experienced_min_years=2, experienced_max_years=10,
                   requirements=[req])
        data = dict(jobs=[job], raw_text="경력 : 2년 이상 ~ 10년 이하 [우대사항] SQLD 등 관련 자격")
        reconcile(reconcile(data))
        self.assertEqual(req["name"], req["evidence"])
        self.assertEqual(len(job["requirements"]), 2)
        self.assertEqual(job["requirements"][1]["applies_to"], "경력")
