import os
import time
from dataclasses import dataclass
from datetime import date, datetime

import httpx

from radar.parse import EASTERN, parse_form4

SUBMISSIONS = "https://data.sec.gov/submissions/"


@dataclass(frozen=True)
class Ref:
    accession: str
    form: str
    accepted_at: datetime
    filed_date: date
    url: str


class Edgar:
    def __init__(self, user_agent=None, transport=None, clock=time.monotonic, sleep=time.sleep):
        user_agent = user_agent or os.environ.get("SEC_USER_AGENT")
        if not user_agent:
            raise RuntimeError("SEC_USER_AGENT is not set; SEC requires a name and contact address")
        self.client = httpx.Client(headers={"User-Agent": user_agent}, transport=transport, timeout=60,
                                   follow_redirects=True)
        self.clock, self.sleep = clock, sleep
        self.last = None

    def get(self, url):
        for attempt in range(4):
            if self.last is not None:
                wait = self.last + 0.11 - self.clock()
                if wait > 0:
                    self.sleep(wait)
            self.last = self.clock()
            response = self.client.get(url)
            if response.status_code not in (429, 503) or attempt == 3:
                break
            self.sleep(2 ** attempt)
        response.raise_for_status()
        return response

    def submissions(self, cik):
        return self.get(f"{SUBMISSIONS}CIK{cik:010d}.json").json()

    def form4_refs(self, cik, since=None):
        data = self.submissions(cik)
        pages = [data["filings"]["recent"]]
        first = since.isoformat() if since else ""
        pages += [self.get(SUBMISSIONS + older["name"]).json() for older in data["filings"]["files"]
                  if older.get("filingTo", first) >= first]
        refs = []
        for page in pages:
            for accession, form, accepted, filed, document in zip(
                    page["accessionNumber"], page["form"], page["acceptanceDateTime"], page["filingDate"],
                    page["primaryDocument"]):
                if form not in ("4", "4/A") or not document.endswith(".xml"):
                    continue
                if document.startswith("xsl"):
                    document = document.split("/", 1)[1]
                when = datetime.fromisoformat(accepted[:19]).replace(tzinfo=EASTERN)
                url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{document}"
                refs.append(Ref(accession, form, when, date.fromisoformat(filed), url))
        return refs

    def filing(self, ref):
        return parse_form4(self.get(ref.url).content, ref.accession, ref.accepted_at, ref.filed_date)
