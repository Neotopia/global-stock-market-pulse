"""Offline tests for F3: every HTTP call is mocked (gate G3 pending)."""

import pytest

from scripts.feasibility import f3_stooq as f3

CSV_OK = "Date,Open,High,Low,Close,Volume\n2026-01-02,1,1,1,1,1\n2026-01-05,1,1,1,1,1\n"


class FakeResp:
    def __init__(self, status, text):
        self.status_code, self.text = status, text


class FakeSession:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.urls = resp, exc, []

    def get(self, url, timeout):
        self.urls.append(url)
        if self.exc:
            raise self.exc
        return self.resp


@pytest.mark.parametrize("ticker,symbol", [
    ("AAPL", "aapl.us"), ("MC.PA", "mc.fr"), ("SAP.DE", "sap.de"),
    ("HSBA.L", "hsba.uk"), ("7203.T", "7203.jp"), ("0700.HK", "0700.hk"),
    ("BRK-B", "brk-b.us"), (" msft ", "msft.us"),
])
def test_to_stooq_symbol(ticker, symbol):
    assert f3.to_stooq_symbol(ticker) == symbol


@pytest.mark.parametrize("bad", ["", "X.ZZ"])
def test_to_stooq_symbol_rejects(bad):
    with pytest.raises(ValueError):
        f3.to_stooq_symbol(bad)


def test_build_url_without_and_with_key():
    assert f3.build_url("aapl.us") == "https://stooq.com/q/d/l/?s=aapl.us&i=d"
    assert f3.build_url("aapl.us", "k1").endswith("&apikey=k1")


def test_redact():
    assert f3.redact("u?s=a&apikey=secret&x=1") == "u?s=a&apikey=REDACTED&x=1"
    assert f3.redact("u?s=a") == "u?s=a"


@pytest.mark.parametrize("status,body,expected", [
    (200, CSV_OK, f3.OK),
    (200, "Get your apikey at stooq.com", f3.KEY_REQUIRED),
    (401, "", f3.KEY_REQUIRED),
    (200, "Exceeded the daily hits limit", f3.QUOTA_EXCEEDED),
    (429, "", f3.QUOTA_EXCEEDED),
    (200, "No data", f3.NOT_FOUND),
    (404, "", f3.NOT_FOUND),
    (200, "Date,Open,High,Low,Close,Volume\n", f3.NOT_FOUND),
    (500, "<html>oops</html>", f3.UNEXPECTED),
])
def test_classify(status, body, expected):
    assert f3.classify(status, body) == expected


def test_count_rows():
    assert f3.count_rows(CSV_OK) == 2
    assert f3.count_rows("") == 0


def test_probe_ok_reports_rows_not_values():
    r = f3.probe("AAPL", None, FakeSession(FakeResp(200, CSV_OK)))
    assert (r.classification, r.row_count, r.message) == (f3.OK, 2, "")
    assert "2026-01-02" not in repr(r)


def test_probe_never_leaks_key():
    s = FakeSession(FakeResp(403, "bad apikey s3cr3t"))
    r = f3.probe("AAPL", "s3cr3t", s)
    assert r.classification == f3.KEY_REQUIRED
    assert "s3cr3t" not in repr(r)
    assert "apikey=s3cr3t" in s.urls[0]


def test_probe_network_error():
    r = f3.probe("AAPL", None, FakeSession(exc=TimeoutError()))
    assert (r.http_status, r.classification, r.message) == (None, f3.UNEXPECTED, "TimeoutError")


def test_run_reads_key_from_env():
    s = FakeSession(FakeResp(200, CSV_OK))
    f3.run(["AAPL"], session=s, env={f3.API_KEY_ENV: "k"})
    f3.run(["AAPL"], session=s, env={})
    assert "apikey=k" in s.urls[0] and "apikey" not in s.urls[1]


def test_main_output_has_no_key(monkeypatch, capsys):
    monkeypatch.setenv(f3.API_KEY_ENV, "s3cr3t")
    monkeypatch.setattr(f3, "run", lambda t: [f3.Result("AAPL", "aapl.us", 200, f3.OK, 2, "")])
    assert f3.main(["AAPL"]) == 0
    out = capsys.readouterr().out
    assert "s3cr3t" not in out and '"api_key_set": true' in out
