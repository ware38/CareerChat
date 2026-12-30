"""API 키 없이 실행: python -m unittest tests.test_resume -v"""
import io
import json
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS

from agent.resume import ResumeError, apply, extract, mask, read_file, rows_from, spoken

EXAMPLE = (Path(__file__).parents[1] / "frontend/resume_example.txt").read_text(encoding="utf-8")


def item(kind, name, skills=(), start=None, end=None, duration=None, output=False):
    return dict(type=kind, name=name, skills=list(skills), start=start, end=end, duration=duration, output=output)


class FakeClient:
    def __init__(self, items, major="소프트웨어학과", gpa=None, scale=None):
        self.data, self.sent, self.responses = dict(major=major, gpa=gpa, gpa_scale=scale, career="신입", items=items), None, self

    def create(self, **kwargs):
        self.sent = kwargs["input"]
        return NS(output_text=json.dumps(self.data, ensure_ascii=False))


class ResumeTest(unittest.TestCase):
    def test_total_experience_is_preserved_for_career_switch(self):
        text = ("가상 지원자 윤하늘 | 경력직 DBA\n총 경력 3년 / 전공 컴퓨터공학\n보유 자격증 SQLD\n"
                "취득 예정 자격증 정보처리기사\n업무 프로젝트: 주문 DB 성능 개선\n"
                "2024.01 ~ 2026.12 PostgreSQL에서 실행 계획을 분석하고 느린 쿼리를 튜닝했어요. 월간 백업 복원 테스트도 담당했습니다.")
        client = FakeClient([item("프로젝트", "주문 DB 성능 개선", ["PostgreSQL"], output=True)])
        for label, expected in (("총 경력 3년", 3), ("총경력: 2년 6개월", 2.5)):
            found = extract(text.replace("총 경력 3년", label), client)
            profile = apply(found, found["evidence"])
            self.assertEqual((profile["career"], profile["experience_years"]), ("경력", expected))
            self.assertEqual(profile["certificates"], ["SQLD"])
        for label in ("프로젝트 경력 3년", "총 경력 3년 이상", "총 경력 3년 14개월", "2024.01 ~ 2026.12"):
            self.assertNotIn("experience_years", extract(text.replace("총 경력 3년", label), client))
        for header in ("지원 구분: 신입", "신입 개발자", "신입"):
            fresh = extract(f"{header}\n총 경력 1년\n부트캠프 프로젝트 12개월", client)
            self.assertEqual(fresh["career"], "신입")
            self.assertNotIn("experience_years", fresh)

    def test_analyst_profile_keeps_earned_cert_and_excludes_teammate_work(self):
        text = ("가상 지원자 이가람 | 데이터 분석가 | 신입\n전공 통계학과, 졸업예정\n"
                "자격증: SQLD 취득, 정보처리기사 응시 예정, ADsP 미취득\n수강: 회귀분석 (Python, pandas)\n"
                "2026.03 ~ 2026.06 | 팀 프로젝트 | 쇼핑몰 고객 이탈 분석\n"
                "Python과 pandas로 고객을 분류하고 SQL로 월별 매출 집계 쿼리를 작성했습니다. Tableau 대시보드를 직접 제작했습니다.\n"
                "Java 서버 구현은 다른 팀원이 담당했습니다.")
        client = FakeClient([item("프로젝트", "쇼핑몰 고객 이탈 분석", ["SQL", "Python", "pandas", "Tableau", "Java"],
                                  "2026-03", "2026-06", output=True),
                             item("자격증", "ADsP"), item("자격증", "정보처리기사")])
        client.data["career"] = "경력"
        found = extract(text, client)
        profile = apply(found, found["evidence"])
        self.assertEqual(profile["career"], "신입")
        self.assertNotIn("experience_years", profile)
        self.assertEqual(profile["certificates"], ["SQLD"])
        self.assertEqual(profile["skills"], ["SQL", "Python", "pandas", "Tableau"])
        self.assertEqual(found["evidence"][0]["months"], 4)

    def test_docx_two_projects_do_not_share_technologies_or_dates(self):
        rows = [
            ("지원 구분", "신입"),
            ("2026.01 ~ 2026.02", "행사 소개 페이지", "JavaScript 개발"),
            ("2026.03 ~ 2026.06", "정산 서비스", "Python으로 REST API를 구현함"),
            ("자격증", "SQLD"),
        ]
        xml = "".join("<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>"
                                         for c in row) + "</w:tr>" for row in rows)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as docx:
            ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
            docx.writestr("word/document.xml", f'<w:document xmlns:w="{ns}"><w:tbl>{xml}</w:tbl></w:document>')
        text = read_file("이수진.docx", buf.getvalue())
        skills = ["JavaScript", "Java", "Python", "REST API", "SQL"]
        client = FakeClient([item("프로젝트", title, skills, "2026-03", "2026-06", output=True)
                             for title in ("행사 소개 페이지", "정산 서비스")])
        client.data["career"] = "경력"
        found = extract(text, client)
        self.assertEqual(found["career"], "신입")
        first, second, cert = found["evidence"]
        self.assertEqual((first["skills"], first["months"]), (["JavaScript"], None))
        self.assertEqual((second["skills"], second["months"]), (["Python", "REST API"], 4))
        self.assertEqual(cert["name"], "SQLD")

    def test_project_bullets_are_kept_with_the_correct_row(self):
        text = "2026.01 | 주문 서비스 (교내)\n- Python으로 서버 개발\n2026.02 | 다른 앱 | Java"
        client = FakeClient([item("프로젝트", "주문 서비스", ["Java", "Python"])])
        saved, = extract(text, client)["evidence"]
        self.assertEqual(saved["skills"], ["Python"])

    def test_certificates_on_one_line_keep_earned_and_drop_pending(self):
        text = "지원유형: 경력\n자격증\nSQLD 취득, 정보처리기사 응시 예정\nADsP 미취득\n전산회계 2급 | 필기 합격"
        for names in ([], ["SQLD 취득"], ["SQLD", "정보처리기사", "ADsP", "전산회계"]):
            found = extract(text, FakeClient([item("자격증", name) for name in names]))
            self.assertEqual(found["career"], "경력")
            self.assertEqual(apply({}, found["evidence"])["certificates"], ["SQLD"])

    def test_certificate_title_and_abbreviation_are_not_two_qualifications(self):
        text = "자격증\nSQL 개발자(SQLD) 취득\n컴퓨터활용능력 1 급 보유\n비고\n인턴 경력"
        names = ["SQL 개발자", "SQLD", "SQL 개발자(SQLD)", "컴퓨터활용능력", "컴퓨터활용능력 1급"]
        found = extract(text, FakeClient([item("자격증", name) for name in names]))
        self.assertEqual(found["career"], "신입")
        self.assertEqual(apply({}, found["evidence"])["certificates"], ["SQLD", "컴퓨터활용능력 1급"])

    def test_rest_work_is_only_recovered_from_the_same_project(self):
        name = "공동구매 서비스 백엔드 개발"
        row = item("프로젝트", name, ["Java", "Spring Boot"], output=True)
        for task, expected in [
            ("REST API를 구현하고 MySQL로 중복 주문을 방지", True),
            ("REST API를 구현할 계획", False),
            ("REST API를 구현하지 않았음", False),
            ("팀원이 REST API를 구현했음", False),
            ("주문 API를 구현했음\n다른 프로젝트 | REST API를 구현했음", False),
        ]:
            with self.subTest(task=task):
                text = f"2026.07 ~ 2026.10 | {name} [4인 팀] Java와 Spring Boot로 {task}"
                saved, = extract(text, FakeClient([row]))["evidence"]
                self.assertEqual("REST API" in saved["skills"], expected)

    def test_원문에_없는_이력과_기술은_버린다(self):
        client = FakeClient([item("자격증", "SQLD"), item("자격증", "정보처리기사"), item("자격증", "SQLD"),
                             item("부트캠프", "AI 데이터 분석 부트캠프", ["Python", "Spark"], "2025-07", "2025-12")], "경영학과")
        out = extract(EXAMPLE, client)
        self.assertEqual([r["name"] for r in out["evidence"]], ["SQLD", "AI 데이터 분석 부트캠프"])
        self.assertEqual((out["evidence"][1]["skills"], out["evidence"][1]["months"]), (["Python"], 6))
        self.assertIsNone(out["major"])

    def test_학점은_원문에_있는_값만_쓴다(self):
        for given, expected in (((3.8, 4.5), (3.8, 4.5)), ((3.9, 4.5), (None, None)), ((3.8, None), (None, None))):
            out = extract(EXAMPLE, FakeClient([], gpa=given[0], scale=given[1]))
            self.assertEqual((out["gpa"], out["gpa_scale"]), expected)

    def test_정수로_읽은_학점도_소수로_저장한다(self):
        out = extract("학점 4/4.5 SQL 강의", FakeClient([], gpa=4, scale=4.5))
        self.assertEqual((out["gpa"], type(out["gpa"]), type(out["gpa_scale"])), (4.0, float, float))

    def test_인턴_기간은_코드가_센다(self):
        rows = [item("인턴", "한빛유통 데이터팀 인턴", start="2026-01", end="2026-02", duration="9개월")]
        self.assertEqual(extract(EXAMPLE, FakeClient(rows))["evidence"][0]["months"], 2)
        rows = [item("인턴", "한빛유통 데이터팀 인턴", start="2026-05", end="2026-02", duration="9개월")]
        self.assertIsNone(extract(EXAMPLE, FakeClient(rows))["evidence"][0]["months"])

    def test_짐작한_날짜보다_적힌_길이를_쓴다(self):
        text = "디지털 마케팅 실무 과정 수료 (8 주, 2025 년 여름)\n통계 특강 수료 (2025년 겨울)"
        rows = [item("부트캠프", "디지털 마케팅 실무 과정", start="2025-06", end="2025-08", duration="8주"),
                item("부트캠프", "통계 특강", start="2025-12", end="2026-02")]
        found = extract(text, FakeClient(rows))["evidence"]
        self.assertEqual([r["months"] for r in found], [2.0, None])

    def test_강의와_자격증에는_기간과_결과물을_쓰지_않는다(self):
        rows = [item("강의", "데이터베이스", ["SQL"], "2023-03", "2026-12", output=True), item("자격증", "SQLD", output=True)]
        found = extract(EXAMPLE, FakeClient(rows))["evidence"]
        self.assertEqual([(r["months"], r["output"]) for r in found], [(None, False), (None, False)])

    def test_주와_개월을_구별하고_한_일도_남긴다(self):
        text = "디지털 마케팅 과정 수료 (8 주): GA4\n마케팅팀 인턴: SNS 콘텐츠를 기획하고 카드뉴스를 제작"
        rows = [item("부트캠프", "디지털 마케팅 과정", ["GA4", "엑셀"], duration="8주"),
                item("인턴", "마케팅팀 인턴", ["SNS 콘텐츠 기획"], duration="6개월")]
        found = extract(text, FakeClient(rows))["evidence"]
        self.assertEqual([(r["skills"], r["months"]) for r in found], [(["GA4"], 2.0), (["SNS 콘텐츠 기획"], None)])

    def test_AI가_빠뜨린_자격증만_더하고_예정은_뺀다(self):
        text = "자격증\n컴퓨터활용능력 1 급 (2025.08)\nSQLD 취득\nADsP 응시 예정\n2026.09 | 정보처리기사 | 필기 합격, 실기 준비 중"
        rows = [item("자격증", n) for n in ("SQLD", "ADsP 응시 예정", "ADsP", "정보처리기사")]
        found = extract(text, FakeClient(rows))["evidence"]
        self.assertEqual([r["name"] for r in found], ["SQLD", "컴퓨터활용능력 1급"])

    def test_자격증_표의_정식명과_약칭은_정식명_하나로_저장한다(self):
        title = "Cloud Certified Developer - Associate"
        label = f"{title} (CC DA)"
        text = f"자격증\n2025.09 | SQLD\n2026.05 | {label}\n교육 및 인턴\n2026.06 | Data Course (DC)"
        for names in ([], [label], ["CC DA"], [title, "CC DA", label]):
            with self.subTest(names=names):
                found = extract(text, FakeClient([item("자격증", n) for n in names]))
                self.assertCountEqual(apply({}, found["evidence"])["certificates"], ["SQLD", title])

    def test_준비중인_자격증과_일반_약어를_이력으로_추가하지_않는다(self):
        text = "프로젝트\n2026.03 | Payroll Service (PS)\n자격증\n2026.09 | 응시 예정 Cloud Associate (CA)"
        self.assertEqual(extract(text, FakeClient([]))["evidence"], [])

    def test_연락처는_AI에_보내지_않는다(self):
        text = "이력서 010-1234-5678 / 02) 123-4567 / +82 10 1234 5678 / me.a@mail.co.kr / 010203-3123456 / 2025.07 ~ 2025.12"
        client = FakeClient([])
        extract(text, client)
        for secret in ("1234", "4567", "mail", "3123456"):
            self.assertNotIn(secret, client.sent)
        self.assertIn("2025.07 ~ 2025.12", client.sent)
        self.assertEqual(mask("공고 2026-518호, 1,725시간"), "공고 2026-518호, 1,725시간")

    def test_깨진_글자가_있어도_보낼_수_있다(self):
        client = FakeClient([])
        extract("SQL 강의 \ud83d 그리고 \ud83d\ude00 수강", client)
        client.sent.encode("utf-8")
        self.assertIn("😀 수강", client.sent)

    def test_워드_파일을_읽고_다른_파일은_안내한다(self):
        ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as docx:
            docx.writestr("word/document.xml", f'<w:document xmlns:w="{ns}"><w:body><w:p><w:r><w:t>자격증 SQLD 취득, 데이터베이스</w:t></w:r>'
                                               '<w:r><w:t> 과목 수강</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>2026.04</w:t></w:r></w:p></w:tc>'
                                               '<w:tc><w:p><w:r><w:t>리눅스마스터 2급</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
        self.assertIn("데이터베이스 과목 수강", read_file("a.DOCX", buffer.getvalue()))
        self.assertIn("2026.04 | 리눅스마스터 2급", read_file("a.docx", buffer.getvalue()))
        for name, data in (("a.hwp", b"x"), ("a.pdf", b"broken"), ("a.docx", b"broken")):
            with self.assertRaises(ResumeError):
                read_file(name, data)

    def test_저장하면_기존_항목도_채우고_취미는_역량에서_뺀다(self):
        rows = [dict(type="프로젝트", name="자전거 분석", skills=["Python"], months=2, output=True),
                dict(type="개인 프로젝트", name="게임", skills=["Unity"], months=None, output=True),
                dict(type="자격증", name=" SQLD ", skills=[], months=None, output=False),
                dict(type=None, name="", skills=[], months=None, output=False)]
        profile = apply(dict(major="통계", preferences={}), rows)
        self.assertEqual((profile["skills"], profile["certificates"], profile["projects"]), (["Python"], ["SQLD"], ["Python 활용 · 자전거 분석 · 프로젝트 경험 · 결과물 보유"]))
        self.assertEqual((len(profile["evidence"]), profile["major"]), (3, "통계"))
        self.assertEqual(rows_from(profile), profile["evidence"])
        profile["certificates"].append("ADsP")  # 대화에서 말한 자격증
        self.assertEqual(rows_from(profile)[-1]["name"], "ADsP")

    def test_인턴_기간을_계산_문장에_적는다(self):
        rows = [dict(type="인턴", name="운영팀", skills=["Linux"], months=4, output=True)]
        self.assertEqual(apply({}, rows)["projects"], ["Linux 활용 · 운영팀 · 인턴 참여 · 4개월 · 결과물 보유"])

    def test_대화에서_말한_경험은_그대로_둔다(self):
        rows = [dict(type="강의", name="데이터베이스", skills=["SQL"], months=None, output=False)]
        profile = apply(dict(projects=["Linux 강의 수강"]), rows)
        self.assertEqual(profile["projects"], ["SQL · 데이터베이스 · 강의 수강", "Linux 강의 수강"])
        said = apply(dict(profile, skills=["SQL", "Docker"]), [])
        self.assertEqual(said["skills"], ["Docker"])
        self.assertEqual((spoken(profile), apply(profile, [])["projects"]), (["Linux 강의 수강"], ["Linux 강의 수강"]))


if __name__ == "__main__":
    unittest.main()
