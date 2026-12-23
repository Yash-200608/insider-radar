import argparse
from datetime import date

import httpx
from sqlalchemy import select

from radar import bulk, db
from radar.config import load_config
from radar.edgar import Edgar
from radar.price import YFinancePrices, store
from radar.universe import build_universe, read_universe, write_universe

UNIVERSE = db.ROOT / "configs" / "universe.csv"
BULK = db.ROOT / "data" / "bulk"


def quarters(first_year, today):
    current = (today.year, (today.month - 1) // 3 + 1)
    return [(y, q) for y in range(first_year, today.year + 1) for q in range(1, 5) if (y, q) < current]


def download(edgar, year, quarter, folder):
    target = folder / f"{year}q{quarter}_form345.zip"
    if target.exists():
        return target
    try:
        content = edgar.get(bulk.URL.format(year=year, quarter=quarter)).content
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 404:
            return None
        raise
    folder.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    partial.write_bytes(content)
    partial.replace(target)
    return target


def ingest_bulk(engine, edgar, ciks, wanted, folder):
    saved, absent = 0, []
    for year, quarter in wanted:
        path = download(edgar, year, quarter, folder)
        if path is None:
            absent.append(f"{year}q{quarter}")
            continue
        saved += db.save(engine, bulk.read_quarter(path, ciks))
    return saved, absent


def ingest_edgar(engine, edgar, ciks, since, until):
    with engine.connect() as conn:
        done = set(conn.execute(select(db.filing.c.accession).where(db.filing.c.precise)).scalars())
    saved, failed = 0, []
    for cik in sorted(ciks):
        batch = []
        for ref in edgar.form4_refs(cik, since):
            day = ref.accepted_at.date()
            if ref.accession in done or (since and day < since) or (until and day > until):
                continue
            try:
                item = edgar.filing(ref)
            except (SyntaxError, ValueError, httpx.HTTPError):
                failed.append(ref)
                continue
            if item.issuer_cik == cik:
                batch.append(item)
        saved += db.save(engine, batch)
    return saved, failed


def universe_ciks():
    ciks = {row["cik"] for row in read_universe(UNIVERSE)}
    if not ciks:
        raise SystemExit("configs/universe.csv is empty; run: radar universe")
    return ciks


def run_universe(args, config):
    edgar, today = Edgar(), date.today()
    wanted = quarters(today.year - config["universe"]["years"] - 1, today)[-config["universe"]["years"] * 4:]
    sources = [path for y, q in wanted if (path := download(edgar, y, q, BULK))]
    rows = build_universe(edgar, sources, wanted[-8:], config["universe"])
    write_universe(UNIVERSE, rows)
    print(f"wrote {len(rows)} companies to {UNIVERSE}")


def run_bulk(args, config):
    ciks = universe_ciks()
    saved, absent = ingest_bulk(db.make_engine(), Edgar(), ciks, quarters(args.from_year, date.today()), BULK)
    print(f"saved {saved} filings; unpublished quarters: {', '.join(absent) or 'none'}")


def run_edgar(args, config):
    ciks = universe_ciks()
    saved, failed = ingest_edgar(db.make_engine(), Edgar(), ciks, args.since, args.until)
    print(f"saved {saved} filings; unreadable: {len(failed)}")
    for ref in failed:
        print(f"  {ref.url}")


def run_prices(args, config):
    engine = db.make_engine()
    with engine.connect() as conn:
        tickers = set(conn.execute(select(db.issuer.c.ticker)).scalars())
    provider, missing = YFinancePrices(), []
    for ticker in sorted(tickers - {""}) + config["prices"]["benchmarks"]:
        try:
            count = store(engine, ticker, provider.daily(ticker, date(2002, 1, 1), date.today()))
        except Exception as error:
            print(f"{ticker}: {type(error).__name__}: {error}")
            count = 0
        if not count:
            missing.append(ticker)
    print(f"no prices for {len(missing)} tickers: {', '.join(missing) or 'none'}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="radar")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate").set_defaults(run=lambda a, c: db.migrate(db.database_url()))
    commands.add_parser("universe").set_defaults(run=run_universe)
    loader = commands.add_parser("ingest-bulk")
    loader.add_argument("--from-year", type=int, default=2006)
    loader.set_defaults(run=run_bulk)
    recent = commands.add_parser("ingest-edgar")
    recent.add_argument("--since", type=date.fromisoformat)
    recent.add_argument("--until", type=date.fromisoformat)
    recent.set_defaults(run=run_edgar)
    commands.add_parser("prices").set_defaults(run=run_prices)
    args = parser.parse_args(argv)
    args.run(args, load_config())


if __name__ == "__main__":
    main()
