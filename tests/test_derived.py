"""A derived field's alert is listed under a component it is built from that alerts on the same
day, so that one break counts once. tests/test_report_js.py checks that the page does the same.
"""

import csv
import io
import json
from datetime import date, timedelta

from chd.api.reports import Column, DailyValue
from chd.catalog import Component, build_catalog
from chd.cli import main
from chd.store import Store
from chd.summary import build_view

TODAY = date(2026, 11, 7)
YESTERDAY = date(2026, 11, 6)
START = TODAY - timedelta(days=91)

# The value of yesterday for each kind. Every other day has the value 100.
VALUE = {"zero": 0.0, "drop": 50.0, "spike": 200.0, "quiet": 100.0}


def _values(cid, kind):
    out, d = [], START
    while d <= TODAY:
        value = VALUE[kind] if d == YESTERDAY else 100.0
        out.append(DailyValue(cid, d, value, None, None, None, None))
        d += timedelta(days=1)
    return out


def _store(path, comps):
    """A finished run. comps holds (id, kind, built from, can alert) for each component. A
    component that is built from others is a derived field."""
    store = Store.open(path)
    rid = store.create_run("dv_1", "Data view One", None, TODAY, "UTC", "0.1")
    rows, values = [], []
    for n, (cid, kind, sources, alerts) in enumerate(comps, start=1):
        rows.append(
            Component(
                cid,
                f"Name {cid.rsplit('/', 1)[1]}",
                "metric",
                "metrics",
                n,
                Column(cid, cid),
                True,
                source="derived" if sources else "event",
                alerts=alerts,
                built_from=tuple(sources),
            )
        )
        values += _values(cid, kind)
    store.add_components(rid, rows)
    store.add_daily_values(rid, values)
    store.finish_run(rid, "ok")
    return store, rid


def _alerts(store, rid):
    cur = store.con.execute("SELECT component_id, alert, event, also FROM alerts(?)", [rid])
    return {cid: (alert, event, also) for cid, alert, event, also in cur.fetchall()}


def test_a_derived_alert_goes_under_its_source_on_the_same_day(tmp_path):
    store, rid = _store(
        tmp_path / "t.duckdb",
        [
            ("metrics/a", "drop", (), True),
            ("metrics/d", "zero", ("metrics/a",), True),
        ],
    )
    got = _alerts(store, rid)
    assert got == {
        "metrics/a": (
            "large drop",
            None,
            [{"component_id": "metrics/d", "name": "Name d", "alert": "dropped to zero"}],
        )
    }


def test_a_derived_alert_stays_on_its_own_when_its_source_does_not_alert(tmp_path):
    store, rid = _store(
        tmp_path / "t.duckdb",
        [
            ("metrics/a", "quiet", (), True),
            ("metrics/b", "drop", (), False),  # cannot raise alerts
            ("metrics/d", "drop", ("metrics/a", "metrics/b"), True),
        ],
    )
    assert _alerts(store, rid) == {"metrics/d": ("large drop", None, [])}


def test_the_first_source_by_id_wins(tmp_path):
    store, rid = _store(
        tmp_path / "t.duckdb",
        [
            ("metrics/b", "spike", (), True),
            ("metrics/a", "drop", (), True),
            ("metrics/d", "spike", ("metrics/a", "metrics/b"), True),
            ("metrics/e", "zero", ("metrics/b",), True),
        ],
    )
    got = _alerts(store, rid)
    assert set(got) == {"metrics/a", "metrics/b"}
    assert [x["component_id"] for x in got["metrics/a"][2]] == ["metrics/d"]
    assert [x["component_id"] for x in got["metrics/b"][2]] == ["metrics/e"]


def test_a_folded_alert_counts_in_no_event(tmp_path):
    # 10 sources and 10 derived fields drop to 0, and 10 components are quiet. Counted once,
    # 10 of the 30 components that collected data is less than half, so there is no event.
    comps = [(f"metrics/s{i:02}", "zero", (), True) for i in range(10)]
    comps += [(f"metrics/d{i:02}", "zero", (f"metrics/s{i:02}",), True) for i in range(10)]
    comps += [(f"metrics/q{i:02}", "quiet", (), True) for i in range(10)]
    store, rid = _store(tmp_path / "t.duckdb", comps)
    got = _alerts(store, rid)
    assert sorted(got) == [f"metrics/s{i:02}" for i in range(10)]
    assert {event for _, event, _ in got.values()} == {None}
    assert store.con.execute("FROM data_view_events(?)", [rid]).fetchall() == []


def test_the_page_data_names_the_sources_of_each_derived_field(tmp_path):
    store, rid = _store(
        tmp_path / "t.duckdb",
        [
            ("metrics/a", "drop", (), True),
            ("metrics/b", "drop", (), True),
            ("metrics/d", "drop", ("metrics/a", "metrics/b"), True),
        ],
    )
    assert build_view(store, rid)["built_from"] == {"metrics/d": ["metrics/a", "metrics/b"]}


def _run(tmp_path, *args):
    store, _ = _store(
        tmp_path / "t.duckdb",
        [("metrics/a", "drop", (), True), ("metrics/d", "zero", ("metrics/a",), True)],
    )
    store.con.close()
    return main(["alerts", "--db", str(tmp_path / "t.duckdb"), "--run", "1", *args])


def test_chd_alerts_lists_the_derived_field_under_its_source(tmp_path, capsys):
    assert _run(tmp_path) == 0
    out = capsys.readouterr().out
    assert "1 large drop" in out and "drop to zero" not in out.split("\n- ")[0]
    lines = out.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("- large drop: Name a"))
    assert lines[at + 1] == (
        "  Also dropped to zero: Name d (metrics/d), a derived field built from it"
    )


def test_chd_alerts_json_and_csv_hold_the_derived_field(tmp_path, capsys):
    assert _run(tmp_path, "--format", "json") == 0
    [run] = json.loads(capsys.readouterr().out)["runs"]
    assert [a["also"] for a in run["alerts"]] == [
        [{"component_id": "metrics/d", "name": "Name d", "alert": "dropped to zero"}]
    ]
    assert _run(tmp_path, "--format", "csv") == 0
    rows = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    assert [r["also"] for r in rows] == ["dropped to zero: Name d (metrics/d)"]


def _row(cid, path=None, source_field=None, kind=None, steps=None):
    row = {"id": cid, "name": cid, "schemaPath": path, "sourceFieldId": source_field}
    if kind:
        row["sourceFieldType"] = kind
    if steps is not None:
        row["fieldDefinition"] = steps
    return row


def test_a_derived_field_is_built_from_the_fields_its_steps_read():
    dims = [
        _row("variables/page", "web.page.name", "ds1.web.page.name"),
        _row("variables/url", "web.page.url"),
        _row("variables/other", "web.other"),
        _row(
            "variables/derived_1",
            "derived one",
            kind="derived",
            steps=[
                {"func": "raw-field", "id": "ds1.web.page.name", "label": "ds1.web.page.name"},
                {"func": "raw-field", "id": "web.page.url", "label": "web.page.url"},
                {"func": "raw-field", "id": "not.in.the.data.view"},
                {"func": "match", "field": "web.other"},  # only raw-field steps count
                "not a step",
            ],
        ),
        # A step that reads another derived field does not count.
        _row(
            "variables/derived_2",
            "derived two",
            kind="derived",
            steps=[{"func": "raw-field", "id": "derived one"}],
        ),
        _row("variables/derived_3", "derived three", kind="derived", steps="not a list"),
    ]
    metrics = [_row("metrics/url_count", "web.page.url")]
    got = {c.id: c.built_from for c in build_catalog(metrics, dims)}
    assert got["variables/derived_1"] == ("metrics/url_count", "variables/page", "variables/url")
    assert got["variables/derived_2"] == ()
    assert got["variables/derived_3"] == ()
    assert got["variables/page"] == ()


def test_the_calendar_leaves_out_a_derived_alert_listed_under_its_source(tmp_path):
    # Both derived fields drop to 0 yesterday. Only the first is built from a component that
    # does too, so only it is left out, as in the alert lists.
    store, rid = _store(
        tmp_path / "c.duckdb",
        [
            ("metrics/a", "zero", (), True),
            ("metrics/b", "zero", ("metrics/a",), True),
            ("metrics/c", "zero", ("metrics/q",), True),
            ("metrics/q", "quiet", (), True),
        ],
    )
    calendar = {c["day"]: c for c in build_view(store, rid)["calendar"]}
    assert calendar[YESTERDAY.isoformat()]["zero"] == ["metrics/a", "metrics/c"]
    assert calendar[YESTERDAY.isoformat()]["alerts"] == 2
    # The day before has no alert, and it is still in the calendar.
    assert calendar[(YESTERDAY - timedelta(days=1)).isoformat()]["alerts"] == 0


def test_an_empty_alerts_value_counts_as_true_for_built_from(tmp_path):
    # Every other query reads an empty alerts value as true, so build_view does too, and the page
    # folds the derived field as the macro does.
    store, rid = _store(
        tmp_path / "t.duckdb",
        [("metrics/a", "zero", (), True), ("metrics/d", "zero", ("metrics/a",), True)],
    )
    store.con.execute("UPDATE components SET alerts = NULL WHERE run_id = ?", [rid])
    assert build_view(store, rid)["built_from"] == {"metrics/d": ["metrics/a"]}


def test_anomaly_days_leaves_out_the_events_of_the_datasets(tmp_path):
    store, rid = _store(tmp_path / "t.duckdb", [("metrics/a", "quiet", (), True)])
    store.add_daily_values(
        rid,
        [
            DailyValue("dataset/ds_a", v.day, v.value, None, None, None, None)
            for v in _values("x", "quiet")
        ],
    )
    found = {
        r[0]
        for r in store.con.execute(
            "SELECT DISTINCT component_id FROM anomaly_days(?, method := 'weekday-median')", [rid]
        ).fetchall()
    }
    assert found == {"metrics/a"}
