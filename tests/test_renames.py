"""Rename tracking: a component whose ID changed since the run before, found by its kind and
schema path. tests/test_cli.py checks the line of chd run and the report."""

from datetime import date, datetime

from chd.api.reports import Column
from chd.catalog import Component
from chd.render.html import render_html
from chd.store import Store
from chd.summary import build_view, renamed_components

TODAY = date(2026, 11, 7)


def _comp(cid, path, kind="metric", name=None):
    return Component(
        cid,
        name or cid,
        kind,
        f"g/{kind}s",
        None,
        Column(cid, cid),
        True,
        source="event",
        schema_path=path,
    )


def _run(store, comps, left_out=(), hour=1):
    rid = store.create_run("dv_1", "Data view One", None, TODAY, "UTC", "0.1")
    store.con.execute(
        "UPDATE runs SET started_at = ? WHERE run_id = ?", [datetime(2026, 11, 7, hour), rid]
    )
    store.add_components(rid, comps)
    store.add_left_out(rid, list(left_out))
    store.finish_run(rid, "ok")
    return rid


def test_a_new_id_with_the_schema_path_of_a_gone_one_is_a_rename(tmp_path):
    store = Store.open(tmp_path / "t.duckdb")
    _run(
        store,
        [
            _comp("metrics/old", "web.a", name="Old name"),
            _comp("metrics/kept", "web.b"),
            _comp("metrics/gone", "web.c"),
            _comp("variables/old", "web.a", kind="dimension"),
        ],
    )
    rid = _run(
        store,
        [
            _comp("metrics/new", "web.a", name="New name"),
            _comp("metrics/kept", "web.b"),
            _comp("metrics/added", "web.d"),
            # Same schema path, other kind: matched only to the dimension.
            _comp("variables/new", "web.a", kind="dimension"),
        ],
        hour=2,
    )
    assert renamed_components(store, rid) == [
        {
            "component_id": "metrics/new",
            "name": "New name",
            "kind": "metric",
            "old_id": "metrics/old",
            "old_name": "Old name",
            "previous_run": 1,
        },
        {
            "component_id": "variables/new",
            "name": "variables/new",
            "kind": "dimension",
            "old_id": "variables/old",
            "old_name": "variables/old",
            "previous_run": 1,
        },
    ]
    page = render_html(build_view(store, rid))
    assert "2 components have a new ID since run 1." in page
    assert "<code>metrics/old</code> is now <code>metrics/new</code>. Its name was Old name" in page


def test_a_schema_path_that_two_new_ids_share_is_no_rename(tmp_path):
    store = Store.open(tmp_path / "t.duckdb")
    _run(store, [_comp("metrics/old", "web.a")])
    rid = _run(store, [_comp("metrics/new1", "web.a"), _comp("metrics/new2", "web.a")], hour=2)
    assert renamed_components(store, rid) == []


def test_a_component_left_out_of_a_run_is_neither_new_nor_gone(tmp_path):
    store = Store.open(tmp_path / "t.duckdb")
    _run(store, [_comp("metrics/old", "web.a")], left_out=[("metrics/new", "n", "metric")])
    rid = _run(
        store,
        [_comp("metrics/new", "web.a")],
        left_out=[("metrics/old", "o", "metric")],
        hour=2,
    )
    assert renamed_components(store, rid) == []


def test_a_component_without_a_schema_path_is_no_rename(tmp_path):
    store = Store.open(tmp_path / "t.duckdb")
    _run(store, [_comp("metrics/old", None)])
    rid = _run(store, [_comp("metrics/new", None)], hour=2)
    assert renamed_components(store, rid) == []


def test_the_first_run_has_no_renames(tmp_path):
    store = Store.open(tmp_path / "t.duckdb")
    rid = _run(store, [_comp("metrics/old", "web.a")])
    assert renamed_components(store, rid) == []
    assert 'id="renamed"' not in render_html(build_view(store, rid))
