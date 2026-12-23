import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from bs4 import BeautifulSoup

from ingestion.crawl import links, process, queue
from ingestion.jobkorea import JobKorea, ROOT, table_rows, inspect_page, prepare

URL = ROOT + "/Recruit/GI_Read/"


class CrawlTest(unittest.TestCase):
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
