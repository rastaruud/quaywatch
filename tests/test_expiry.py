from app import expiry as x


def test_domain_cleaning_and_guess():
    assert x.clean_domain(" Example.COM. ") == "example.com"
    assert x.clean_domain("not a domain") == "" and x.clean_domain("10.0.0.5") == ""
    assert x.guess_domain("nas.home.example.com") == "example.com"
    assert x.guess_domain("shop.example.co.uk") == "example.co.uk"
    assert x.guess_domain("10.0.0.5") == "" and x.guess_domain("localhost") == ""


def test_rdap_expiry_parsing():
    doc = {"events": [{"eventAction": "registration", "eventDate": "2015-01-01T00:00:00Z"},
                      {"eventAction": "expiration", "eventDate": "2027-03-04T12:00:00Z"}]}
    ts = x.parse_rdap_expiry(doc)
    assert ts is not None and round(x.days_left(ts, now=ts - 86400 * 30)) == 30
    assert x.parse_rdap_expiry({"events": []}) is None and x.parse_rdap_expiry([]) is None
    assert x.parse_rdap_expiry({"events": [{"eventAction": "expiration", "eventDate": "garbage"}]}) is None


def _pts(start, per_day, hours=48, n=96):
    return [(i * hours * 3600 / n, start + per_day * (i * hours / n / 24)) for i in range(n)]


def test_forecast_growing_disk():
    days, slope = x.forecast_days(_pts(80.0, 2.0))
    assert abs(slope - 2.0) < 0.05
    last = 80 + 2 * 2 * (95 / 96)
    assert abs(days - (100 - last) / 2.0) < 0.5


def test_forecast_flat_or_shrinking_or_too_little_data():
    assert x.forecast_days(_pts(50.0, 0.0))[0] is None
    assert x.forecast_days(_pts(50.0, -1.0))[0] is None
    assert x.forecast_days(_pts(50.0, 1.0, hours=2))  == (None, 0.0)      # spans less than 6 hours
    assert x.forecast_days([(0, 1), (1, 2)]) == (None, 0.0)
