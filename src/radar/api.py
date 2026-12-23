from datetime import date

from fastapi import FastAPI, HTTPException, Query
from sqlalchemy import Numeric, cast, func, select

from radar import db
from radar.cluster import at_least, find_clusters
from radar.config import load_config
from radar.eventstudy import PricesDisabled, run_study
from radar.price import DbPrices

NOTES = [
    "The universe holds only companies with at least one open-market insider buy in the last five years.",
    "Survivorship bias: the price source often lacks delisted tickers, which are listed as missing.",
    "Overlapping event windows are correlated, so the intervals are likely too narrow.",
    "Filings loaded from the quarterly data sets are treated as public after the close on their filing date.",
    "Trades under 10b5-1 plans are included; the flag exists only from 2023.",
]


def create_app(engine, provider, config):
    app = FastAPI(title="insider cluster-buy radar")
    cache = {}

    def issuers():
        with engine.connect() as conn:
            return {r.cik: {"cik": r.cik, "ticker": r.ticker, "name": r.name}
                    for r in conn.execute(select(db.issuer))}

    def clusters(cik=None, large_only=False):
        buys = db.load_buys(engine, cik)
        if large_only:
            buys = at_least(buys, config["min_buy_value"])
        return find_clusters(buys, config["window_days"], config["min_insiders"]), buys

    def summary(cluster, names):
        return {"id": cluster.id, **names[cluster.cik], "first_trade": cluster.first_trade,
                "signal_date": cluster.signal_date, "insiders": len(cluster.insiders), "value": cluster.value,
                "unpriced_buys": cluster.unpriced}

    def owner_names():
        with engine.connect() as conn:
            return dict(conn.execute(select(db.owner.c.cik, db.owner.c.name)).all())

    def buy_rows(buys, names):
        return [{"insider": b.insider, "insider_name": names.get(b.insider, ""), "trade_date": b.trade_date,
                 "public_at": b.public_at, "value": b.value}
                for b in sorted(buys, key=lambda b: (b.trade_date, b.insider))]

    @app.get("/clusters")
    def list_clusters(cik: int | None = None, ticker: str | None = None, since: date | None = None,
                      until: date | None = None, min_insiders: int = 0, large_only: bool = False,
                      limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)):
        names = issuers()
        found = [
            c for c in clusters(cik, large_only)[0]
            if (ticker is None or names[c.cik]["ticker"] == ticker.upper())
            and (since is None or c.signal_date.date() >= since)
            and (until is None or c.signal_date.date() <= until)
            and len(c.insiders) >= min_insiders
        ]
        found.sort(key=lambda c: (c.signal_date, c.id), reverse=True)
        return {"total": len(found), "items": [summary(c, names) for c in found[offset:offset + limit]]}

    @app.get("/clusters/{cluster_id}")
    def one_cluster(cluster_id: str, large_only: bool = False):
        head = cluster_id.split("-")[0]
        if head.isdigit():
            for cluster in clusters(int(head), large_only)[0]:
                if cluster.id == cluster_id:
                    return {**summary(cluster, issuers()), "buys": buy_rows(cluster.buys, owner_names())}
        raise HTTPException(404, "unknown cluster")

    @app.get("/companies")
    def companies():
        return sorted(issuers().values(), key=lambda c: c["ticker"])

    @app.get("/companies/{cik}")
    def company(cik: int, large_only: bool = False):
        names = issuers()
        if cik not in names:
            raise HTTPException(404, "unknown company")
        found, buys = clusters(cik, large_only)
        return {**names[cik], "buys": buy_rows(buys, owner_names()),
                "clusters": [summary(c, names) for c in found]}

    @app.get("/study")
    def study(large_only: bool = False):
        with engine.connect() as conn:
            stamp = tuple(conn.execute(select(func.count(), func.max(db.filing.c.accepted_at))
                                       .select_from(db.filing)).one())
            stamp += tuple(conn.execute(select(func.count(), func.sum(cast(db.price_bar.c.close, Numeric)),
                                               func.max(db.price_bar.c.date))).one())
        if provider is None:
            raise HTTPException(503, "prices are disabled")
        key = stamp, large_only
        if key not in cache:
            tickers = {cik: row["ticker"] for cik, row in issuers().items()}
            settings = config["study"]
            try:
                result = run_study(
                    clusters(large_only=large_only)[0], tickers, provider, config["prices"]["benchmarks"],
                    tuple(settings["windows"]), tuple(settings["estimation"]),
                    settings["bootstrap"], settings["placebo"], today=date.today())
            except PricesDisabled:
                raise HTTPException(503, "prices are disabled")
            for old in [k for k in cache if k[0] != stamp]:
                del cache[old]
            minimum = config["min_buy_value"] if large_only else 0
            notes = NOTES + ([f"The ${minimum:,} minimum was chosen after looking at the data, so treat this "
                              "as exploratory."] if large_only else [])
            cache[key] = {**result, "notes": notes, "min_buy_value": minimum}
        return cache[key]

    return app


def app_from_env():
    config = load_config()
    engine = db.make_engine()
    provider = DbPrices(engine) if config["prices"]["enabled"] else None
    return create_app(engine, provider, config)
