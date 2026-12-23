from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta


@dataclass(frozen=True)
class Buy:
    cik: int
    insider: int
    trade_date: date
    public_at: datetime
    value: float | None


def known_total(buys):
    values = [b.value for b in buys if b.value is not None]
    return sum(values) if values else None


def at_least(buys, minimum):
    totals = defaultdict(float)
    for b in buys:
        totals[b.cik, b.insider, b.trade_date] += b.value or 0
    return [b for b in buys if totals[b.cik, b.insider, b.trade_date] >= minimum]


@dataclass(frozen=True)
class Cluster:
    cik: int
    first_trade: date
    signal_date: datetime
    insiders: tuple[int, ...]
    value: float | None
    buys: tuple = ()

    @property
    def unpriced(self):
        return sum(b.value is None for b in self.buys)

    @property
    def id(self):
        return f"{self.cik}-{self.first_trade:%Y%m%d}"


def qualifying_spans(buys, window, min_insiders):
    end = 0
    for start, anchor in enumerate(buys):
        while end < len(buys) and buys[end].trade_date - anchor.trade_date <= window:
            end += 1
        if len({b.insider for b in buys[start:end]}) >= min_insiders:
            yield start, end


def signal_time(members, window, min_insiders):
    known = []
    for moment in sorted({b.public_at for b in members}):
        known = sorted((b for b in members if b.public_at <= moment), key=lambda b: b.trade_date)
        if next(qualifying_spans(known, window, min_insiders), None):
            return moment


def find_clusters(buys, window_days=30, min_insiders=2):
    window = timedelta(days=window_days)
    by_cik = defaultdict(list)
    for buy in buys:
        by_cik[buy.cik].append(buy)
    clusters = []
    for cik in sorted(by_cik):
        ordered = sorted(by_cik[cik], key=lambda b: (b.trade_date, b.public_at, b.insider))
        spans = []
        for start, end in qualifying_spans(ordered, window, min_insiders):
            if spans and start < spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], end)
            else:
                spans.append([start, end])
        for start, end in spans:
            members = ordered[start:end]
            clusters.append(Cluster(
                cik, members[0].trade_date, signal_time(members, window, min_insiders),
                tuple(sorted({b.insider for b in members})), known_total(members), tuple(members)))
    return clusters
