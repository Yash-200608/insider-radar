import io
import zipfile

import httpx

from radar import cli, db
from radar.edgar import Edgar
from radar.universe import build_universe, sample, sector

from conftest import FIXTURES


def bulk_zip():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path in (FIXTURES / "bulk_min").iterdir():
            archive.write(path, path.name)
    return buffer.getvalue()


def handler(request):
    url = str(request.url)
    if url.endswith("2024q1_form345.zip"):
        return httpx.Response(200, content=bulk_zip())
    if url.endswith("CIK0000000100.json"):
        block = {"accessionNumber": ["x-1", "x-2"], "form": ["4", "4"], "filingDate": ["2024-03-06"] * 2, "primaryDocument": ["good.xml", "bad.xml"],
                 "acceptanceDateTime": ["2024-03-06T17:00:00.000Z"] * 2}
        return httpx.Response(200, json={"sic": "3571", "filings": {"recent": block, "files": []}})
    if url.endswith("good.xml"):
        return httpx.Response(200, content=(FIXTURES / "form4_buy.xml").read_bytes())
    if url.endswith("bad.xml"):
        return httpx.Response(200, content=b"<broken")
    return httpx.Response(404)


def edgar():
    return Edgar("test agent", transport=httpx.MockTransport(handler), sleep=lambda s: None)


def test_bulk_ingest_skips_unpublished_quarters(clean, tmp_path):
    saved, absent = cli.ingest_bulk(clean, edgar(), {100}, [(2024, 1), (2024, 2)], tmp_path)
    assert (saved, absent) == (2, ["2024q2"])
    assert (tmp_path / "2024q1_form345.zip").exists()
    assert not list(tmp_path.glob("*.part"))


def test_edgar_ingest_reports_unreadable_filings(clean):
    saved, failed = cli.ingest_edgar(clean, edgar(), {100}, None, None)
    assert saved == 1 and [f.accession for f in failed] == ["x-2"]
    assert cli.ingest_edgar(clean, edgar(), {100}, None, None)[0] == 0
    assert len(db.load_buys(clean)) == 1


def test_sample_spreads_across_sectors():
    candidates = [{"cik": i, "sector": "Tech" if i < 20 else "Energy"} for i in range(24)]
    picked = sample(candidates, 8, seed=1)
    assert sorted(c["sector"] for c in picked).count("Energy") == 4
    assert picked == sample(candidates, 8, seed=1)


def test_sector_from_sic():
    assert [sector(s) for s in ("1311", "3571", "6022", "7372", "", None)] == [
        "Mining and energy", "Manufacturing", "Finance", "Services", "Unknown", "Unknown"]


def test_build_universe_filters_by_float_and_requires_recent_buys(tmp_path):
    def route(request):
        url = str(request.url)
        if "frames" in url:
            if not url.endswith("CY2024Q2I.json"):
                return httpx.Response(404)
            return httpx.Response(200, json={"data": [
                {"cik": 100, "val": 500_000_000, "end": "2024-06-30"},
                {"cik": 999, "val": 90_000_000_000, "end": "2024-06-30"}]})
        return httpx.Response(200, json={"sic": "3571"})

    client = Edgar("test agent", transport=httpx.MockTransport(route), sleep=lambda s: None)
    settings = {"size": 5, "min_float": 300_000_000, "max_float": 10_000_000_000, "seed": 1}
    rows = build_universe(client, [FIXTURES / "bulk_min"], [(2024, 2), (2024, 1)], settings)
    assert rows == [{"cik": 100, "ticker": "ACME", "name": "Acme Corp", "sector": "Manufacturing"}]
