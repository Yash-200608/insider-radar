from datetime import date, datetime, timedelta

from radar.cluster import Buy, at_least, find_clusters
from radar.parse import EASTERN

START = date(2024, 1, 2)


def buy(insider, day, filed=None, value=100.0, cik=1):
    traded = START + timedelta(days=day)
    public = START + timedelta(days=day + 2 if filed is None else filed)
    return Buy(cik, insider, traded, datetime(public.year, public.month, public.day, 17, tzinfo=EASTERN), value)


def test_day_30_inside_day_31_outside():
    assert len(find_clusters([buy(1, 0), buy(2, 30)])) == 1
    assert find_clusters([buy(1, 0), buy(2, 31)]) == []


def test_same_insider_twice_is_not_a_cluster():
    assert find_clusters([buy(1, 0), buy(1, 5)]) == []


def test_late_filing_delays_signal_date():
    cluster, = find_clusters([buy(1, 0, filed=40), buy(2, 5)])
    assert cluster.signal_date.date() == START + timedelta(days=40)
    assert cluster.first_trade == START


def test_signal_is_first_moment_any_pair_is_public():
    cluster, = find_clusters([buy(1, 0, filed=90), buy(2, 3), buy(3, 6)])
    assert cluster.signal_date.date() == START + timedelta(days=8)


def test_overlapping_windows_merge_into_one_event():
    cluster, = find_clusters([buy(1, 0), buy(2, 20), buy(3, 45)])
    assert (cluster.insiders, cluster.value) == ((1, 2, 3), 300.0)
    assert cluster.signal_date.date() == START + timedelta(days=22)


def test_separate_windows_and_companies_stay_separate():
    buys = [buy(1, 0), buy(2, 1), buy(1, 100), buy(2, 101), buy(1, 0, cik=2), buy(2, 200, cik=2)]
    assert [(c.cik, c.first_trade) for c in find_clusters(buys)] == [
        (1, START), (1, START + timedelta(days=100))]


def test_minimum_insiders_is_configurable():
    assert find_clusters([buy(1, 0), buy(2, 1)], min_insiders=3) == []


def test_minimum_size_adds_up_one_insiders_lines_for_a_day():
    buys = [buy(1, 0, value=6000), buy(1, 0, value=6000), buy(2, 1, value=9999), buy(3, 2, value=None),
            buy(4, 3, value=10_000)]
    assert [b.insider for b in at_least(buys, 10_000)] == [1, 1, 4]


def test_cluster_value_skips_unknown_prices():
    cluster, = find_clusters([buy(1, 0, value=None), buy(2, 1, value=50.0)])
    assert (cluster.value, cluster.unpriced) == (50.0, 1)
    cluster, = find_clusters([buy(1, 0, value=None), buy(2, 1, value=None)])
    assert cluster.value is None
