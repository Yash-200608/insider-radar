from datetime import date

import pandas as pd

from radar.price import DbPrices, store


def test_stored_prices_replace_previous_series(clean):
    store(clean, "ACME", pd.Series([1.0, 2.0], index=pd.to_datetime(["2024-01-02", "2024-01-03"])))
    store(clean, "ACME", pd.Series([5.0, float("nan")], index=pd.to_datetime(["2024-01-03", "2024-01-04"])))
    series = DbPrices(clean).daily("ACME", date(2024, 1, 1), date(2024, 2, 1))
    assert list(series) == [5.0]
    assert DbPrices(clean).daily("NONE", date(2024, 1, 1), date(2024, 2, 1)).empty
