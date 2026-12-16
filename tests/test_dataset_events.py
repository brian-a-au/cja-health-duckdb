"""Dataset events: the dataset_events() macro. A dataset event is a dataset with at least
DATASET_EVENT_MIN alerts of any kind on one day, from at least EVENT_SHARE of its components
that collected data and can raise alerts. tests/test_report_js.py checks that the page finds the
same events.
"""

import json
from datetime import date, timedelta

import pytest

from chd.api.reports import Column, DailyValue
from chd.catalog import Component, Dataset
from chd.cli import main
from chd.store import Store
from chd.summary import DATASET_EVENT_MIN, EVENT_SHARE

TODAY = date(2026, 11, 7)
YESTERDAY = date(2026, 11, 6)
START = TODAY - timedelta(days=91)

# The value of yesterday for each kind. Every other day has the value 100. "unused" is 0 on
# every day.
VALUE = {"zero": 0.0, "drop": 50.0, "spike": 200.0, "quiet": 100.0}


def _values(cid, kind):
    out, d = [], START
    while d <= TODAY:
        if kind == "unused":
            value = 0.0
        else:
            value = VALUE[kind] if d == YESTERDAY else 100.0
        out.append(DailyValue(cid, d, value, None, None, None, None))
        d += timedelta(days=1)
    return out


def _store(path, comps, datasets=()):
    """A finished run. comps holds (id, kind, dataset IDs) for each component, and optionally
    whether it can raise alerts and what it is built from."""
    store = Store.open(path)
    rid = store.create_run("dv_1", "Data view One", None, TODAY, "UTC", "0.1")
    rows, values = [], []
    for n, (cid, kind, ids, *more) in enumerate(comps, start=1):
        alerts = more[0] if more else True
        built_from = more[1] if len(more) > 1 else ()
        rows.append(
            Component(
                cid,
                cid,
                "metric",
                "metrics",
                n,
                Column(cid, cid),
                True,
                source="derived" if built_from else "event",
                dataset_ids=tuple(ids),
                alerts=alerts,
                built_from=tuple(built_from),
            )
        )
        values += _values(cid, kind)
    store.add_components(rid, rows)
    store.add_daily_values(rid, values)
    store.add_datasets(rid, list(datasets))
    store.finish_run(rid, "ok")
    return store, rid


def _events(store, rid):
    cur = store.con.execute("FROM dataset_events(?)", [rid])
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def test_the_limits_are_half_and_3():
    # views.sql writes these numbers, and docs/duckdb.md gives them.
    assert (EVENT_SHARE, DATASET_EVENT_MIN) == (0.5, 3)


@pytest.mark.parametrize(
    ("alerting", "quiet", "is_event"),
    [
        (2, 2, False),  # half, but 1 below the minimum
        (3, 3, True),  # half, and the minimum
        (3, 4, False),  # the minimum, but below half
        (4, 3, True),  # more than half
    ],
)
def test_a_dataset_event_needs_half_of_its_components_and_at_least_3(
    tmp_path, alerting, quiet, is_event
):
    kinds = ["zero", "drop", "spike"]
    comps = [(f"metrics/a{i}", kinds[i % 3], ["ds_a"]) for i in range(alerting)]
    comps += [(f"metrics/q{i}", "quiet", ["ds_a"]) for i in range(quiet)]
    # Another dataset whose components are all quiet.
    comps += [(f"metrics/b{i}", "quiet", ["ds_b"]) for i in range(5)]
    store, rid = _store(tmp_path / "t.duckdb", comps, [Dataset("ds_a", "Web events", "event")])
    want = [
        {
            "run_id": rid,
            "day": YESTERDAY,
            "dataset_id": "ds_a",
            "name": "Web events",
            "type": "event",
            "alerts": alerting,
            "components": alerting + quiet,
        }
    ]
    assert _events(store, rid) == (want if is_event else [])


def test_who_counts_in_a_dataset(tmp_path):
    comps = [
        # ds_a: 3 alerts of 4 components that collected data. One of the alerts is in ds_b too.
        ("metrics/a1", "zero", ["ds_a"]),
        ("metrics/a2", "drop", ["ds_a"]),
        ("metrics/both", "spike", ["ds_a", "ds_b"]),
        ("metrics/a3", "quiet", ["ds_a"]),
        # Never collected data, so it does not count.
        ("metrics/unused", "unused", ["ds_a"]),
        # Cannot raise alerts, so it does not count.
        ("metrics/lookup", "zero", ["ds_a"], False),
        # ds_b: the alert of metrics/both and 2 more, of 5 components.
        ("metrics/b1", "zero", ["ds_b"]),
        ("metrics/b2", "drop", ["ds_b"]),
        ("metrics/b3", "quiet", ["ds_b"]),
        ("metrics/b4", "quiet", ["ds_b"]),
        # A derived field whose alert is listed under metrics/b1 does not count.
        ("metrics/derived", "zero", ["ds_c"], True, ["metrics/b1"]),
        ("metrics/c1", "zero", ["ds_c"]),
        ("metrics/c2", "zero", ["ds_c"]),
    ]
    store, rid = _store(tmp_path / "t.duckdb", comps)
    got = [(e["dataset_id"], e["alerts"], e["components"], e["name"]) for e in _events(store, rid)]
    # ds_c has 2 alerts of 3 components, below the minimum of 3.
    assert got == [("ds_a", 3, 4, None), ("ds_b", 3, 5, None)]


def test_chd_alerts_gives_each_dataset_event_a_line(tmp_path, capsys):
    comps = [(f"metrics/a{i}", "zero", ["ds_a"]) for i in range(3)]
    comps += [("metrics/q", "quiet", ["ds_b"])]
    store, _ = _store(tmp_path / "t.duckdb", comps, [Dataset("ds_a", "Web events", "event")])
    store.con.close()
    db = str(tmp_path / "t.duckdb")
    assert main(["alerts", "--db", db, "--run", "1"]) == 0
    line = (
        "3 of the 3 components of Web events (event dataset) that collected data and can raise "
        "alerts had an alert on 2026-11-06."
    )
    assert f"Dataset event: {line}\n" in capsys.readouterr().out
    assert main(["alerts", "--db", db, "--run", "1", "--format", "json"]) == 0
    [run] = json.loads(capsys.readouterr().out)["runs"]
    assert run["dataset_events"] == [
        {
            "dataset_id": "ds_a",
            "name": "Web events",
            "type": "event",
            "alerts": 3,
            "components": 3,
            "text": line,
        }
    ]
