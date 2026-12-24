"""API 키 없이 실행: python -m unittest tests.test_parser -v"""
import copy
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent.parser import PostingParseError, parse_posting

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = json.loads((ROOT / "agent/samples/posting_format.json").read_text(encoding="utf-8"))
RAW = SAMPLE["raw_text"]
NAMES = {"company": None, "role_names": ["데이터 분석", "마케팅"]}
DATA, MARKETING = SAMPLE["jobs"]


class FakeClient:
    """OpenAI 대신 미리 정한 답을 차례로 돌려준다."""
    def __init__(self, *answers, status="completed"):
        self.answers, self.status, self.prompts = list(answers), status, []
        self.responses = self

    def parse(self, **kwargs):
        reply = self.create(**kwargs)
        parsed = kwargs["text_format"].model_validate_json(reply.output_text)
        return SimpleNamespace(status=reply.status, output_parsed=parsed)

    def create(self, **kwargs):
        self.prompts.append(kwargs["input"])
        answer = self.answers.pop(0)
        text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        return SimpleNamespace(status=self.status, output_text=text)


def changed(**values):
    """데이터 분석 직무의 첫 조건만 바꾼 답."""
    job = copy.deepcopy(DATA)
    job["requirements"][0].update(values)
    return job


class ParserTest(unittest.TestCase):
    def test_b_두_직무_연동(self):
        raw_text = """
    예시기업 신입사원 채용

    데이터 분석은 정규직,
    마케팅은 채용연계형 인턴을 모집합니다.

    신입 데이터 분석 직무는 SQL 활용이 필수이며
    Python 프로젝트 경험을 우대합니다.

    신입 마케팅 직무는 콘텐츠 기획 경험이 필수입니다.
    """
        sample = json.loads((ROOT / "examples/career_api_v1/CareerChat_posting_sample_v3.json").read_text(encoding="utf8"))
        client = FakeClient({**NAMES, "company": sample["company"]}, *sample["jobs"])
        result = parse_posting(raw_text, client)
        self.assertEqual(result["company"], sample["company"])
        self.assertEqual(result["jobs"], sample["jobs"])

    def test_invalid_schema(self):
        for job in (changed(kind="invalid"), {**DATA, "career":"미기재"},
                    {**DATA, "experienced_min_years":True}):
            with self.assertRaises(PostingParseError):
                parse_posting(RAW, FakeClient(NAMES, job, job))


    def test_직무마다_따로_물어_모두_돌려준다(self):
        client = FakeClient(NAMES, DATA, MARKETING)
        self.assertEqual(parse_posting(RAW, client)["jobs"], SAMPLE["jobs"])
        self.assertIn("조건을 뽑을 직무: 데이터 분석", client.prompts[1])
        self.assertIn("조건을 뽑을 직무: 마케팅", client.prompts[2])

    def test_원문에_없는_회사명은_null(self):
        client = FakeClient({**NAMES, "company": "지어낸회사"}, DATA, MARKETING)
        self.assertIsNone(parse_posting(RAW, client)["company"])

    def test_원문에_있는_회사명은_유지(self):
        client = FakeClient({**NAMES, "company": "예시기업"}, DATA, MARKETING)
        self.assertEqual(parse_posting("예시기업 채용. " + RAW, client)["company"], "예시기업")

    def test_줄바꿈이_달라도_원문_그대로_돌려준다(self):
        raw = RAW.replace("SQL 활용이", "SQL\n활용이")
        result = parse_posting(raw, FakeClient(NAMES, DATA, MARKETING))
        self.assertIn(result["jobs"][0]["requirements"][0]["evidence"], raw)

    def test_가짜_근거는_이유를_알려_주고_다시_묻는다(self):
        client = FakeClient(NAMES, changed(evidence="SQL 3년 이상 필수"), DATA, MARKETING)
        self.assertEqual(len(parse_posting(RAW, client)["jobs"]), 2)
        self.assertIn("원문에 없는 근거", client.prompts[2])

    def test_두_번_모두_실패하면_예외(self):
        for bad in (changed(evidence="SQL 3년 이상 필수"), "JSON 아님"):
            with self.subTest(bad=bad), self.assertRaises(PostingParseError):
                parse_posting(RAW, FakeClient(NAMES, bad, bad))

    def test_직무를_못_찾으면_예외(self):
        empty = {"company": None, "role_names": []}
        with self.assertRaises(PostingParseError):
            parse_posting(RAW, FakeClient(empty, empty))

    def test_끊긴_답과_빈_원문은_예외(self):
        with self.assertRaises(PostingParseError):
            parse_posting(RAW, FakeClient(NAMES, NAMES, status="incomplete"))
        with self.assertRaises(PostingParseError):
            parse_posting("  ", FakeClient())

    def test_근거에_없는_키워드와_근무지는_버린다(self):
        job = {**changed(keywords=["SQL", "Oracle"]), "location": "부산"}
        result = parse_posting(RAW, FakeClient(NAMES, job, MARKETING))["jobs"][0]
        self.assertIsNone(result["location"])
        self.assertEqual(result["requirements"][0]["keywords"], ["SQL"])

    def test_신입_직무에_경력자_조건이_섞이면_예외(self):
        bad = changed(applies_to="경력")
        with self.assertRaises(PostingParseError):
            parse_posting(RAW, FakeClient(NAMES, bad, bad))

    def test_한_경력만_뽑는_직무의_조건은_공통으로_통일(self):
        client = FakeClient(NAMES, changed(applies_to="신입"), MARKETING)
        requirement = parse_posting(RAW, client)["jobs"][0]["requirements"][0]
        self.assertEqual(requirement["applies_to"], "공통")

    def test_실제로_섞였던_결과를_바로잡는다(self):
        """12/23 gpt-4o-mini가 실제로 낸 답. 마케팅에 Python 우대가 섞였다."""
        python = {"kind": "preferred", "evidence": "Python 프로젝트 경험을 우대합니다.",
                  "applies_to": "공통", "keywords": ["Python"]}
        data = {**DATA, "requirements": [DATA["requirements"][0], {**python, "name": "Python"}]}
        marketing = {**MARKETING, "requirements": [
            *MARKETING["requirements"], {**python, "name": "Python 프로젝트 경험"}]}
        client = FakeClient(NAMES, data, marketing, {"roles": ["데이터 분석"]})
        jobs = parse_posting(RAW, client)["jobs"]
        self.assertEqual([q["name"] for q in jobs[0]["requirements"]], ["SQL", "Python 프로젝트 경험"])
        self.assertEqual([q["name"] for q in jobs[1]["requirements"]], ["콘텐츠 기획 경험"])
        self.assertIn("확인할 문장: 신입 데이터 분석 직무는 SQL", client.prompts[3])
        self.assertNotIn("마케팅", client.prompts[3].split("확인할 문장: ")[1])

    def test_진짜_공통_조건은_모든_직무에_남는다(self):
        raw = RAW + " 모든 직무는 운전면허가 필수입니다."
        common = {"kind": "required", "name": "운전면허", "evidence": "운전면허가 필수",
                  "applies_to": "공통", "keywords": []}
        a, b = ({**j, "requirements": [*j["requirements"], common]} for j in (DATA, MARKETING))
        client = FakeClient(NAMES, a, b, {"roles": ["데이터 분석", "마케팅"]})
        for job in parse_posting(raw, client)["jobs"]:
            self.assertIn(common, job["requirements"])

    def test_직무마다_따로_적힌_같은_문구는_그대로_둔다(self):
        raw = "[영업]\n엑셀 필수\n[회계]\n엑셀 필수\n"
        req = {"kind": "required", "name": "엑셀", "evidence": "엑셀 필수",
               "applies_to": "공통", "keywords": ["엑셀"]}
        jobs = [{"role": n, "location": None, "career": None, "employment_type": None,
                 "experienced_min_years": None, "experienced_max_years": None, "requirements": [req]}
                for n in ("영업", "회계")]
        client = FakeClient({"company": None, "role_names": ["영업", "회계"]}, *jobs)
        self.assertEqual(parse_posting(raw, client)["jobs"], jobs)

    def test_샘플_원문과_응답_일치(self):
        samples = ROOT / "agent/samples"
        self.assertEqual((samples / "posting.txt").read_text(encoding="utf-8").strip(), RAW)
        source = json.loads((samples / "chat_ok.json").read_text(encoding="utf-8"))["sources"][0]
        for key in ("employment_type", "experienced_min_years", "experienced_max_years"):
            self.assertEqual(DATA[key], source[key])

    def test_고용형태와_지역별_포지션_유지(self):
        jobs = [{**DATA, "role": "영업", "location": city, "employment_type": kind,
                 "career": "경력", "experienced_min_years": 2, "experienced_max_years": high,
                 "requirements": []}
                for city, kind, high in [("서울", "정규직", 5), ("서울", "계약직", None),
                                         ("대전", "정규직", 5)]]
        names = [f"영업({j['location']}, {j['employment_type']})" for j in jobs]
        raw = "서울 영업 정규직 경력 2~5년, 서울 영업 계약직 경력 2년 이상, 대전 영업 정규직 경력 2~5년"
        client = FakeClient({**NAMES, "role_names": names}, *jobs)
        self.assertEqual(parse_posting(raw, client)["jobs"], jobs)

    def test_잘못된_경력과_고용형태_거부(self):
        for low, high, career, kind in [(-1, None, "경력", "인턴"), (5, 2, "경력", None),
                                        (2, None, "신입", None), (None, None, "경력", "미상")]:
            bad = {**DATA, "career": career, "employment_type": kind,
                   "experienced_min_years": low, "experienced_max_years": high}
            with self.subTest(job=bad), self.assertRaises(PostingParseError):
                parse_posting(RAW, FakeClient(NAMES, bad, bad))

    def test_기존_v1_키가_그대로_있다(self):
        path = ROOT / "examples/career_api_v1/sample_posting.json"
        v1 = json.loads(path.read_text(encoding="utf-8"))
        result = parse_posting(RAW, FakeClient(NAMES, DATA, MARKETING))
        for old, new in zip(v1["jobs"], result["jobs"], strict=True):
            self.assertEqual(old["role"], new["role"])
            for a, b in zip(old["requirements"], new["requirements"], strict=True):
                self.assertEqual(a, {k: b[k] for k in a})


if __name__ == "__main__":
    unittest.main()
