"""chd run with several data views: --data-view more than once, or --all-data-views."""

import json
from datetime import date

import duckdb
import pytest
from fakes import ApiError, FakeClient, data_view, is_anomaly_trend, paged

from chd.cli import main, run_fetch
from chd.store import Store

CONFIG = {"org_id": "o@AdobeOrg", "client_id": "cid-12345", "secret": "sec-67890", "scopes": "x"}
METRICS = [{"id": f"metrics/orders{i}", "name": f"Orders {i}"} for i in (1, 2, 3)] + [
    {"id": "metrics/occurrences", "name": "Occurrences", "type": "int"}
]
DIMS = [
    {"id": "variables/web.webPageDetails.name", "name": "Page Name"},
    {"id": "variables/page", "name": "Page"},
]
DATA_VIEWS = [("dv_1", "Alpha Data view"), ("dv_2", "Beta Data view"), ("dv_3", "Gamma Data view")]


def fake(data_views=DATA_VIEWS, posts=None, broken=()):
    """A client that sees these data views. A data view in broken fails when its details are read."""
    gets = {"/data/dataviews": paged([{"id": r, "name": n} for r, n in data_views])}
    for data_view_id, name in data_views:
        detail = data_view(data_view_id, name)
        if data_view_id in broken:
            detail = ApiError(500, "Adobe had a problem", "server_error")
        gets[f"/data/dataviews/{data_view_id}"] = detail
        gets[f"/data/dataviews/{data_view_id}/metrics"] = paged(METRICS)
        gets[f"/data/dataviews/{data_view_id}/dimensions"] = paged(DIMS)
    return FakeClient(gets=gets, posts=posts)


@pytest.fixture
def run(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(CONFIG), encoding="utf-8")

    def go(client, *options):
        argv = ["run", "--config", str(cfg), "--db", str(tmp_path / "t.duckdb")]
        argv += ["--date", "2026-11-07", "--out", str(tmp_path / "out"), *options]
        return main(argv, client_factory=lambda creds: client)

    return go


def stored(tmp_path):
    store = Store.open(tmp_path / "t.duckdb", read_only=True)
    try:
        return [(r["data_view_id"], r["status"]) for r in reversed(store.list_runs())]
    finally:
        store.con.close()


def test_data_view_id_more_than_once_checks_each_data_view(run, tmp_path, capsys):
    client = fake()
    assert run(client, "--data-view", "dv_1", "--data-view", "Beta Data view") == 0
    out = capsys.readouterr().out
    assert stored(tmp_path) == [("dv_1", "ok"), ("dv_2", "ok")]
    assert len(list((tmp_path / "out").glob("*.html"))) == 2
    assert "Data view 1 of 2: dv_1" in out and "Data view 2 of 2: dv_2" in out
    assert "Run 1 for dv_1 finished with status: ok" in out
    assert "Run 2 for dv_2 finished with status: ok" in out
    assert out.count("Alerts for 2026-11-06: ") == 2
    assert out.rstrip().endswith("Checked 2 data views: 2 ok, 0 partial, 0 failed.")
    # The data view list is read once, not once for each data view.
    lists = [c for c in client.calls if c[1] == "/data/dataviews"]
    assert len(lists) == 1


def test_all_data_views_checks_every_data_view_the_credential_sees(run, tmp_path):
    assert run(fake(), "--all-data-views") == 0
    assert [r for r, _ in stored(tmp_path)] == ["dv_1", "dv_2", "dv_3"]


def test_the_same_data_view_twice_is_checked_once(run, tmp_path, capsys):
    assert run(fake(), "--data-view", "dv_2", "--data-view", "beta data view") == 0
    assert stored(tmp_path) == [("dv_2", "ok")]
    out = capsys.readouterr().out
    assert "Data view" not in out and "Checked" not in out


def test_a_failed_data_view_does_not_stop_the_others(run, tmp_path, capsys):
    assert run(fake(broken={"dv_2"}), "--all-data-views") == 1
    captured = capsys.readouterr()
    assert [r for r, _ in stored(tmp_path)] == ["dv_1", "dv_3"]
    assert "Error for dv_2: Adobe API error 500 [server_error]" in captured.err
    assert "Checked 3 data views: 2 ok, 0 partial, 1 failed." in captured.out


def test_a_failed_sign_in_stops_every_data_view(run, tmp_path, capsys):
    # A failed sign-in means the credential is broken, so every later data view would fail too.
    from chd.api.auth import WRONG_SECRET, SignInError

    def sign_in_fails(body):
        raise SignInError(WRONG_SECRET)

    assert run(fake(posts=[(lambda body: True, sign_in_fails)]), "--all-data-views") == 1
    captured = capsys.readouterr()
    assert stored(tmp_path) == [("dv_1", "failed")]
    assert "Data view 2 of 3" not in captured.out
    assert "Checked 3 data views" not in captured.out
    assert "\nError: Sign-in failed: the client secret is wrong." in captured.err


def test_a_temporary_sign_in_problem_fails_only_that_data_view(run, tmp_path, capsys):
    from chd.api.auth import SignInUnavailable

    def unavailable(params):
        raise SignInUnavailable("Sign-in failed: Adobe's sign-in service answered HTTP 503.")

    client = fake()
    client.gets["/data/dataviews/dv_2"] = unavailable
    assert run(client, "--all-data-views") == 1
    captured = capsys.readouterr()
    assert [r for r, _ in stored(tmp_path)] == ["dv_1", "dv_3"]
    assert "Error for dv_2: Sign-in failed: Adobe's sign-in service answered HTTP 503." in (
        captured.err
    )
    assert "Checked 3 data views: 2 ok, 0 partial, 1 failed." in captured.out


def test_a_report_that_cannot_be_written_does_not_stop_the_others(tmp_path, capsys):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(CONFIG), encoding="utf-8")
    taken = tmp_path / "taken"
    taken.write_text("not a folder", encoding="utf-8")
    argv = ["run", "--config", str(cfg), "--db", str(tmp_path / "t.duckdb"), "--date"]
    argv += ["2026-11-07", "--out", str(taken), "--all-data-views"]
    assert main(argv, client_factory=lambda creds: fake()) == 1
    captured = capsys.readouterr()
    assert [r for r, _ in stored(tmp_path)] == ["dv_1", "dv_2", "dv_3"]
    assert captured.err.count("The report could not be written to") == 3
    assert "Error for dv_3: The report could not be written to" in captured.err
    assert "Checked 3 data views: 0 ok, 0 partial, 3 failed." in captured.out


def test_a_database_error_in_one_data_view_is_one_line_and_the_others_go_on(
    run, tmp_path, capsys, monkeypatch
):
    def fetch(client, store, opts, **kw):
        if opts.data_view_id == "dv_1":
            raise duckdb.IOException("IO Error: No space left on device\nmore detail")
        return run_fetch(client, store, opts, **kw)

    monkeypatch.setattr("chd.cli.run_fetch", fetch)
    assert run(fake(), "--data-view", "dv_1", "--data-view", "dv_2") == 1
    cap = capsys.readouterr()
    assert (
        "Error for dv_1: the database could not be read or written (IOException). "
        "IO Error: No space left on device\n" in cap.err
    )
    assert "more detail" not in cap.err and "Traceback" not in cap.err
    assert stored(tmp_path) == [("dv_2", "ok")]
    assert "Checked 2 data views: 1 ok, 0 partial, 1 failed." in cap.out


def test_a_database_error_with_one_data_view_is_one_line(run, capsys, monkeypatch):
    def fetch(*a, **kw):
        raise duckdb.IOException("IO Error: No space left on device")

    monkeypatch.setattr("chd.cli.run_fetch", fetch)
    assert run(fake(), "--data-view", "dv_1") == 1
    err = capsys.readouterr().err
    assert err.startswith("Error: the database could not be read or written (IOException).")
    assert "Traceback" not in err


def test_a_partial_data_view_gives_exit_code_3(run, tmp_path, capsys):
    def dv_2_anomaly(body):
        return is_anomaly_trend(body) and body.get("dataId") == "dv_2"

    client = fake(posts=[(dv_2_anomaly, ApiError(403, "no", "invalid_access"))])
    assert run(client, "--data-view", "dv_1", "--data-view", "dv_2") == 3
    assert stored(tmp_path) == [("dv_1", "ok"), ("dv_2", "partial")]
    assert "1 ok, 1 partial, 0 failed" in capsys.readouterr().out


def test_a_wrong_name_stops_before_any_run(run, tmp_path, capsys):
    client = fake()
    assert run(client, "--data-view", "dv_1", "--data-view", "No Such Data view") == 1
    assert "No data view has the ID or name 'No Such Data view'" in capsys.readouterr().err
    # The run stored nothing, so it leaves no new database behind.
    assert not (tmp_path / "t.duckdb").exists() and client.posted() == []


def test_all_data_views_without_data_views_is_an_error(run, capsys):
    assert run(fake(data_views=[]), "--all-data-views") == 1
    assert "sees no data views" in capsys.readouterr().err


@pytest.mark.parametrize("options", [[], ["--data-view", "dv_1", "--all-data-views"]])
def test_data_view_id_or_all_data_views_is_needed_but_not_both(run, capsys, options):
    with pytest.raises(SystemExit) as e:
        run(fake(), *options)
    assert e.value.code == 2
    assert "--data-view" in capsys.readouterr().err


def test_a_network_error_in_one_data_view_shows_only_its_type(run, tmp_path, capsys):
    import requests

    client = fake()
    client.gets["/data/dataviews/dv_1"] = lambda params: (_ for _ in ()).throw(
        requests.ConnectionError("https://analytics.adobe.io/secret-path")
    )
    assert run(client, "--data-view", "dv_1", "--data-view", "dv_2") == 1
    err = capsys.readouterr().err
    assert "Error for dv_1: the request failed with a network error (ConnectionError)." in err
    assert "secret-path" not in err
    assert stored(tmp_path) == [("dv_2", "ok")]


def test_alert_line_counts_each_kind(tmp_path, capsys):
    from datetime import date, timedelta

    from chd.api.reports import Column, DailyValue
    from chd.catalog import Component
    from chd.cli import _alert_line

    store = Store.open(tmp_path / "a.duckdb")
    rid = store.create_run("dv_1", "S", None, date(2026, 11, 7), "UTC", "0")
    comps = [
        Component(f"metrics/orders{i}", f"E{i}", "metric", "metrics", None, Column("c", "c"), True)
        for i in (1, 2, 3)
    ]
    store.add_components(rid, comps)
    NONE = (None, None, None, None)
    values = []
    day = date(2026, 8, 8)
    while day <= date(2026, 11, 7):
        friday = day.weekday() == 4
        y = day == date(2026, 11, 6)
        values += [
            DailyValue("metrics/orders1", day, 0.0 if y else (100.0 if friday else 0.0), *NONE),
            DailyValue("metrics/orders2", day, 50.0 if y else (100.0 if friday else 0.0), *NONE),
            DailyValue("metrics/orders3", day, 40.0 if y else (100.0 if friday else 0.0), *NONE),
        ]
        day += timedelta(days=1)
    store.add_daily_values(rid, values)
    store.finish_run(rid, "ok")
    line = _alert_line(store, rid, 0.30, 0.50)
    assert line == (
        "Alerts for 2026-11-06: 0 unusual values, 2 large drops, 0 large spikes, 1 drop to zero"
    )
    assert _alert_line(store, rid, 0.55, 0.50) == (
        "Alerts for 2026-11-06: 0 unusual values, 1 large drop, 0 large spikes, 1 drop to zero"
    )


def test_a_data_view_with_an_answer_in_another_form_does_not_stop_the_others(run, tmp_path, capsys):
    client = fake()
    client.gets["/data/dataviews/dv_2"] = [1]
    assert run(client, "--all-data-views") == 1
    captured = capsys.readouterr()
    assert stored(tmp_path) == [("dv_1", "ok"), ("dv_3", "ok")]
    assert "Error for dv_2: " in captured.err and "the data view" in captured.err
    assert captured.out.rstrip().endswith("Checked 3 data views: 2 ok, 0 partial, 1 failed.")


def test_the_lines_of_several_data_views_cannot_change_the_terminal(run, tmp_path, capsys):
    client = fake(data_views=[("rs\x1b1", "Alpha"), ("rs\u202e2", "Beta")], broken=("rs\x1b1",))
    run(client, "--all-data-views")
    captured = capsys.readouterr()
    out = captured.out + captured.err
    assert "Data view 1 of 2: rs?1" in out and "Error for rs?1: " in out
    assert "Data view 2 of 2: rs?2" in out and " for rs?2 finished with status: " in out
    assert "\x1b" not in out and "\u202e" not in out


def test_chd_runs_prints_a_stored_data_view_id_that_cannot_change_the_terminal(tmp_path, capsys):
    store = Store.open(tmp_path / "t.duckdb")
    rid = store.create_run("rs\x1b1", "Alpha", None, date(2026, 11, 7), "UTC", "0.1")
    store.finish_run(rid, "ok")
    store.con.close()
    assert main(["runs", "--db", str(tmp_path / "t.duckdb")]) == 0
    out = capsys.readouterr().out
    assert " rs?1 " in out and "\x1b" not in out
