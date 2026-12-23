import csv
import random
from collections import defaultdict

import httpx

from radar.bulk import read_quarter

FLOAT_URL = "https://data.sec.gov/api/xbrl/frames/dei/EntityPublicFloat/USD/CY{year}Q{quarter}I.json"
DIVISIONS = (
    (1, 9, "Agriculture"), (10, 14, "Mining and energy"), (15, 17, "Construction"), (20, 39, "Manufacturing"),
    (40, 49, "Transport and utilities"), (50, 51, "Wholesale"), (52, 59, "Retail"), (60, 67, "Finance"),
    (70, 89, "Services"),
)


def sector(sic):
    major = int(sic) // 100 if sic else 0
    return next((name for low, high, name in DIVISIONS if low <= major <= high), "Unknown")


def buyers(sources):
    found = {}
    for source in sources:
        for item in read_quarter(source):
            insider = any(o.officer or o.director for o in item.owners)
            bought = any(t.code == "P" and t.acquired == "A" and not t.derivative for t in item.transactions)
            if insider and bought and item.ticker not in ("", "NONE", "N/A"):
                seen = found.get(item.issuer_cik)
                if seen is None or item.filed_date >= seen[0]:
                    found[item.issuer_cik] = item.filed_date, item.ticker, item.issuer_name
    return found


def public_floats(edgar, quarters):
    latest = {}
    for year, quarter in quarters:
        try:
            frame = edgar.get(FLOAT_URL.format(year=year, quarter=quarter)).json()
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                continue
            raise
        for row in frame["data"]:
            if row["cik"] not in latest or row["end"] > latest[row["cik"]][0]:
                latest[row["cik"]] = row["end"], row["val"]
    return {cik: value for cik, (_, value) in latest.items()}


def sample(candidates, size, seed):
    rng = random.Random(seed)
    groups = defaultdict(list)
    for candidate in candidates:
        groups[candidate["sector"]].append(candidate)
    for members in groups.values():
        rng.shuffle(members)
    picked = []
    while len(picked) < size and any(groups.values()):
        for name in sorted(groups):
            if groups[name] and len(picked) < size:
                picked.append(groups[name].pop())
    return picked


def build_universe(edgar, sources, quarters, settings):
    found = buyers(sources)
    floats = public_floats(edgar, quarters)
    ciks = sorted(c for c in found if settings["min_float"] <= floats.get(c, -1) <= settings["max_float"])
    random.Random(settings["seed"]).shuffle(ciks)
    candidates = []
    for cik in ciks[:settings["size"] * 8]:
        try:
            sic = edgar.submissions(cik).get("sic")
        except httpx.HTTPStatusError:
            continue
        candidates.append({"cik": cik, "ticker": found[cik][1], "name": found[cik][2], "sector": sector(sic)})
    return sample(candidates, settings["size"], settings["seed"])


def write_universe(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, ["cik", "ticker", "name", "sector"])
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: (r["sector"], r["ticker"])))


def read_universe(path):
    with open(path, encoding="utf-8", newline="") as handle:
        return [{**row, "cik": int(row["cik"])} for row in csv.DictReader(handle)]
