"""외부 본문은 허용한 공개 경로에만 요청한다. OCR은 검수용으로 격리한다."""
from io import BytesIO
import json
import re
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from ingestion.jobkorea import AGENT
from ingestion.core.sections import sections

KAKAO = "https://career.kakaostyle.com"
IMAGE = "https://imgraph.jobkorea.co.kr"


class Supplement:
    def __init__(self, client):
        self.client = client
        self.rules = {}
        self.last = {}
        self.listing = None

    def _allow(self, host, url):
        if host not in self.rules:
            rules = RobotFileParser()
            try:
                text = self.client._read(host+"/robots.txt")
            except HTTPError as exc:
                if exc.code != 404:
                    raise
                text = ""
            rules.parse(text.splitlines())
            self.rules[host] = rules
        rules = self.rules[host]
        if not rules.can_fetch(AGENT,url):
            raise ValueError("외부 사이트 수집 제한")
        if host in self.last:
            sleep(max(0,self.last[host]+max(3,rules.crawl_delay(AGENT) or 0)-monotonic()))
        self.last[host] = monotonic()

    def company(self, page):
        if page["homepage"] != KAKAO+"/jobs" or page["company"] not in ("㈜카카오스타일","카카오스타일"):
            raise ValueError("회사 채용 홈페이지에서 상세 공고 확인 필요")
        if self.listing is None:
            self._allow(KAKAO,KAKAO+"/jobs")
            self.listing = BeautifulSoup(self.client._read(KAKAO+"/jobs"),"html.parser")
        links = {a["href"] for a in self.listing.select("a[href]")
                 if re.fullmatch(r"/job_posting/[a-zA-Z0-9_-]+",a["href"])
                 and a.h3 and a.h3.get_text(strip=True)==page["title"]}
        if len(links) != 1:
            raise ValueError("공식 목록에서 제목이 정확히 일치하는 공고가 한 건이어야 합니다.")
        url = KAKAO+links.pop()
        self._allow(KAKAO,url)
        soup = BeautifulSoup(self.client._read(url),"html.parser")
        if not soup.h1 or soup.h1.get_text(strip=True)!=page["title"]:
            raise ValueError("공식 공고 제목 불일치")
        text = soup.get_text("\n",strip=True).split("지원하기",1)[-1]
        if "이런 분과 함께하고 싶어요" not in text or len(text)<200:
            raise ValueError("공식 공고 지원 요건 확인 필요")
        page.update(single_text=text.split("서류는 이런",1)[0],detail_url=url)

    def image(self, url):
        if not re.fullmatch(re.escape(IMAGE)+r"/images/jobkorea/[\w-]+\.(?:png|jpe?g)",url,re.I):
            raise ValueError("이미지 자동 수집 대상 외. 원본 직접 확인 필요")
        self._allow(IMAGE,url)
        with self.client.opener.open(Request(url,headers={"User-Agent":AGENT}),timeout=20) as res:
            data = res.read(8000001)
        if len(data)>8000000:
            raise ValueError("이미지 용량 제한 초과")
        from ingestion.core.win_ocr import recognize
        return recognize(BytesIO(data))

    def enrich(self, page, folder, ocr):
        if page["rows"] or (page.get("legacy_text") and (not page.get("image_urls")
                or any(kind == "required" for kind, _, _ in sections(page["legacy_text"])))):
            return
        text = page.get("description","")
        if page["count"]==1 and "채용 홈페이지에서 직접" in text:
            self.company(page)
        elif page["count"]==1 and len(text)>200 and (
                re.search(r"자격\s*요건|지원\s*자격|필수\s*요건",text)
                or any(k == "required" for k, _, _ in sections(text))):
            page["single_text"] = text
        elif page.get("image_urls"):
            urls = list(dict.fromkeys(page["image_urls"]))
            if not ocr:
                raise ValueError("이미지형 공고. --ocr 옵션으로 검수용 텍스트 추출 가능 여부 확인")
            if len(urls)>6:
                raise ValueError("이미지 6장 초과. 직접 확인 필요")
            path = folder/(page["number"]+".ocr.txt")
            if not path.exists():
                parts, errors = [], []
                for url in urls:
                    try:
                        parts.append(self.image(url))
                        errors.append(None)
                    except ValueError as exc:
                        parts.append("")
                        errors.append(str(exc)[:100])
                        if len(urls) == 1:
                            raise
                output = "\n\n".join(parts)
                if len(output.strip())<100:
                    raise ValueError("OCR 본문 부족")
                review = dict(number=page["number"], company=page.get("company"),
                              title=page.get("title"), images=[
                                  dict(url=u, characters=len(t), extracted=bool(t.strip()), reason=e)
                                  for u, t, e in zip(urls, parts, errors, strict=True)],
                              sections=[dict(kind=k, heading=h, text=t.strip())
                                        for k,h,t in sections(output)])
                path.with_suffix(".json").write_text(
                    json.dumps(review, ensure_ascii=False, indent=2), encoding="utf8")
                with path.open("x",encoding="utf8") as file:
                    file.write(output)
            raise ValueError("OCR 원문 대조 필요 · "+path.name)
        else:
            raise ValueError("직무별 상세 본문을 확인할 수 없습니다.")
