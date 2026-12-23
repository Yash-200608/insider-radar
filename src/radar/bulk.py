import csv
import io
import zipfile
from collections import defaultdict
from datetime import datetime, time
from pathlib import Path

from radar.parse import EASTERN, Filing, Owner, Quarantined, build_txn, flag

URL = "https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/{year}q{quarter}_form345.zip"

csv.field_size_limit(10_000_000)


def sec_date(value):
    return datetime.strptime(value, "%d-%b-%Y").date()


def rows(source, name):
    source = Path(source)
    if source.is_dir():
        with open(source / name, encoding="utf-8", errors="replace", newline="") as handle:
            yield from csv.DictReader(handle, delimiter="\t", quoting=csv.QUOTE_NONE)
        return
    with zipfile.ZipFile(source) as archive:
        with archive.open(name) as raw:
            handle = io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline="")
            yield from csv.DictReader(handle, delimiter="\t", quoting=csv.QUOTE_NONE)


def read_quarter(source, ciks=None):
    submissions = {
        row["ACCESSION_NUMBER"]: row
        for row in rows(source, "SUBMISSION.tsv")
        if row["DOCUMENT_TYPE"] in ("4", "4/A") and (ciks is None or int(row["ISSUERCIK"]) in ciks)
    }
    owners = defaultdict(list)
    for row in rows(source, "REPORTINGOWNER.tsv"):
        if row["ACCESSION_NUMBER"] in submissions:
            roles = row["RPTOWNER_RELATIONSHIP"].replace(" ", "").lower().split(",")
            owners[row["ACCESSION_NUMBER"]].append(
                Owner(int(row["RPTOWNERCIK"]), row["RPTOWNERNAME"], "officer" in roles, "director" in roles))
    transactions, quarantined = defaultdict(list), defaultdict(list)
    for name, key, derivative in (("NONDERIV_TRANS.tsv", "NONDERIV_TRANS_SK", False),
                                  ("DERIV_TRANS.tsv", "DERIV_TRANS_SK", True)):
        for row in rows(source, name):
            accession = row["ACCESSION_NUMBER"]
            if accession not in submissions:
                continue
            seq = int(row[key]) * 2 + derivative
            item = build_txn(seq, row["TRANS_DATE"] or "", sec_date, row["TRANS_CODE"], row["TRANS_SHARES"],
                             row["TRANS_PRICEPERSHARE"], row["TRANS_ACQUIRED_DISP_CD"],
                             row["DIRECT_INDIRECT_OWNERSHIP"], derivative)
            (quarantined if isinstance(item, Quarantined) else transactions)[accession].append(item)
    for accession, row in submissions.items():
        filed = sec_date(row["FILING_DATE"])
        original = (row.get("DATE_OF_ORIG_SUB") or "").strip()
        yield Filing(
            accession=accession,
            form=row["DOCUMENT_TYPE"],
            issuer_cik=int(row["ISSUERCIK"]),
            issuer_name=row["ISSUERNAME"],
            ticker=row["ISSUERTRADINGSYMBOL"].strip().upper(),
            filed_date=filed,
            accepted_at=datetime.combine(filed, time(23, 59), tzinfo=EASTERN),
            precise=False,
            orig_filed_date=sec_date(original) if original else None,
            aff10b5one=flag(row.get("AFF10B5ONE")),
            owners=owners[accession],
            transactions=transactions[accession],
            quarantined=quarantined[accession],
        )
