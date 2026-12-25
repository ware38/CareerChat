import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from bs4 import BeautifulSoup

from ingestion.crawl import links, process, queue
from ingestion.jobkorea import JobKorea, ROOT, table_rows, inspect_page, prepare, _details
from ingestion.supplement import Supplement, KAKAO

URL = ROOT + "/Recruit/GI_Read/"


class CrawlTest(unittest.TestCase):
    def test_ocr_cuts_in_whitespace(self):
        from PIL import Image, ImageDraw
        from ingestion.win_ocr import tiles
        src = Image.new("RGBA", (300, 1900), (0, 0, 0, 0))
        ImageDraw.Draw(src).rectangle((10, 1480, 250, 1510), fill="black")
        parts = list(tiles(src))
        self.assertLess(parts[0].height, 2960)
        self.assertEqual(sum(im.height for im in parts), 3800)
        self.assertEqual(parts[0].getpixel((0, 0)), (255, 255, 255))

    def test_partial_ocr_does_not_publish(self):
        from ingestion.publish_backend import read
        s = Supplement(Mock())
        page = dict(rows=[], count=1, image_urls=["first", "second"], number="123")
        text = "자격요건\n" + "기술 경험\n"*25 + "우대사항\nSQL 경험"
        with TemporaryDirectory() as tmp, patch.object(s, "image", side_effect=[text,ValueError("형식")]):
            with self.assertRaisesRegex(ValueError, "대조"):
                s.enrich(page, Path(tmp), True)
            review = read(Path(tmp) / "123.ocr.json")
            self.assertFalse(review["images"][1]["extracted"])
            self.assertEqual(review["sections"][1]["kind"], "preferred")
            self.assertNotIn("single_text", page)

    def test_application_button_is_not_a_role(self):
        page = dict(selected="a", positions={"a": {"positionTitle": "홈페이지 지원"}},
                    count=1, single_text="영업 및 개발 모집")
        with self.assertRaisesRegex(ValueError, "지원 방식"):
            prepare(page)

    def test_adjacent_utf8_frames(self):
        html = "<p>개발 요건</p>"
        stream = '1:{"htmlContent":"$ab"}\n2:T3,한ab:T%x,%s' % (len(html.encode()),html)
        self.assertEqual([s.text for s in _details(stream)],["개발 요건"])

    def test_exact_company_title(self):
        client = Mock()
        client._read.side_effect = ["User-agent: *\nAllow: /",
            '<a href="/job_posting/123"><h3>백엔드 (물류)</h3></a>',
            "<h1>백엔드 (물류)</h1>지원하기 이런 분과 함께하고 싶어요"+"Java 경력 "*45]
        supplement = Supplement(client)
        page = dict(company="㈜카카오스타일",homepage=KAKAO+"/jobs",title="백엔드 (뷰티)")
        with self.assertRaises(ValueError):
            supplement.company(page)
        page["title"] = "백엔드 (물류)"
        with patch("ingestion.supplement.sleep"):
            supplement.company(page)
        self.assertEqual(page["detail_url"], KAKAO+"/job_posting/123")
        self.assertIn("Java",page["single_text"])

    def test_image_is_review_only(self):
        supplement = Supplement(Mock())
        with self.assertRaises(ValueError):
            supplement.image("https://example.org/test.png")
        page = dict(rows=[],count=1,image_urls=["img","img"],number="123")
        with TemporaryDirectory() as tmp, patch.object(supplement,"image",return_value="가"*150) as ocr:
            with self.assertRaisesRegex(ValueError,"대조"):
                supplement.enrich(page,Path(tmp),True)
            ocr.assert_called_once()
            self.assertTrue((Path(tmp)/"123.ocr.txt").exists())
            self.assertNotIn("single_text",page)

    def test_legacy_frame(self):
        base = dict(jobHubId="hub",title="DBA 채용",statusType="POSTING",deleted=False,
                    post=dict(postingCompanyName="예시"),
                    overview=dict(recruitment=dict(workFields=["DBA"]),employments=[]))
        data = dict(base=base,extension=dict(common=dict(jobId=123,crawlBlocked=False)))
        frame = "/Recruit/GI_Read_Comt_Ifrm?Gno=123&isHiringCenter=false&hideMapView=false"
        stream = json.dumps([data,dict(src=frame)],separators=(",",":"))
        html = "<script>self.__next_f.push([1,"+json.dumps(stream)+"])</script>"
        read = Mock(return_value="<p>"+"SQL 서버 운영 경험 필수 "*12+"</p>")
        with self.assertRaises(ValueError):
            inspect_page(html,URL+"12",read)
        read.assert_not_called()
        draft = prepare(inspect_page(html,URL+"123",read))
        read.assert_called_once_with(ROOT+frame)
        self.assertEqual(draft["position"]["source_url"], URL+"123")
        self.assertIn("SQL 서버",draft["raw_text"])

    def test_discovery(self):
        html = f"""<a href="/Recruit/GI_Read/1?sc=9"></a>
        <a href="{URL}1?positionId=XY"></a>
        <a href="//other.test/Recruit/GI_Read/2"></a>"""
        self.assertEqual(queue(links(html)), [
            dict(number="1", requested=["XY"], status="pending")])
        with self.assertRaises(ValueError):
            queue(["https://other.test/Recruit/GI_Read/1"])

    def test_columns(self):
        html = """<table><tr><th>모집 분야</th><th>자격요건 및 우대사항</th><th>인원</th></tr>
        <tr><td>DBA</td><td>SQL</td><td>1</td></tr></table>
        <table><tr><th>직무</th><th>필수요건</th><th>우대사항</th><th>근무지</th></tr>
        <tr><td>개발</td><td>Java</td><td>SQLD</td><td>서울</td></tr></table>"""
        self.assertEqual(list(table_rows(BeautifulSoup(html,"html.parser"))), [
            ["DBA","","SQL",""],["개발","","Java\n[우대사항] SQLD","서울"]])

    def test_robots(self):
        client = JobKorea()
        client._read = Mock(return_value="User-agent: *\nDisallow: /Search/")
        with self.assertRaises(PermissionError):
            client.search("DBA")
        client._read.assert_called_once_with(ROOT+"/robots.txt")

    @patch("ingestion.crawl.inspect_page")
    def test_resume_retry(self, inspect):
        client = Mock()
        client.fetch.side_effect = [HTTPError(URL+"1",429,"slow down",{},None),"ok","ok"]
        inspect.side_effect = [
            dict(number=n, count=1, company="테스트", title="모집", period={},status="POSTING",
                 positions={"p":dict(positionId="p",positionTitle="DBA",overview={"employmentTypes":[]})},
                 rows=[["DBA","관리","SQL 필수","서울"]]) for n in ("2","1")]
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            process(client,folder,queue([URL+"1",URL+"2"]),2)
            items = json.loads((folder/"queue.json").read_text(encoding="utf8"))
            self.assertEqual([i["status"] for i in items],["failed","pending"])
            process(client,folder,items,2)
            process(client,folder,items,2,retry=True)
            self.assertEqual([i["status"] for i in items],["done","done"])
            self.assertEqual([c.args[0] for c in client.fetch.call_args_list],[URL+"1",URL+"2",URL+"1"])
            self.assertTrue((folder/"2_p.json").is_file())
