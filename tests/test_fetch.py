import json
from datetime import UTC, date, datetime, timedelta

import pytest
from fakes import (
    FakeClient,
    breakdown_dimension,
    counted_dimension,
    date_range,
    fake_for,
    instances_response,
    is_anomaly_trend,
    is_instances,
    is_trend,
    metric_ids,
    ranked_response,
    restricted_dimensions,
    restricted_metrics,
    trend_response,
)

from chd.api.client import ApiError
from chd.api.reports import MALFORMED, Column, trend_body
from chd.catalog import Selection
from chd.config import ConfigError
from chd.dates import RunWindow
from chd.fetch import (
    DATA_VIEW_EXPANSION,
    NO_DATASET_NAMES,
    RunOptions,
    fetch_catalog,
    probe_anomaly,
    read_catalog,
    run_fetch,
)
from chd.store import Store

TODAY = date(2026, 11, 7)
W = RunWindow.for_today(TODAY)
NO_COMPONENTS_MSG = (
    "The API returned no dimensions or metrics for this data view. "
    "The credential's product profile probably hides them."
)


def metric_rows(n):
    return [{"id": f"metrics/m{i}", "name": f"Metric {i}"} for i in range(1, n + 1)]


def custom_dims():
    return [
        {"id": "variables/channel", "name": "Channel"},
        {"id": "variables/page", "name": "Page"},
    ]


@pytest.fixture
def store(tmp_path):
    return Store.open(tmp_path / "t.duckdb")


def opts(**kw):
    kw.setdefault("today", TODAY)
    return RunOptions(data_view_id="dv_1", **kw)


def issues(store, run_id):
    return store.con.execute(
        "select scope, component_id, code, message from issues where run_id = ?"
        " order by scope, component_id",
        [run_id],
    ).fetchall()


def issue_codes(store, run_id):
    return {r[2] for r in issues(store, run_id)}


def values_for(store, run_id, cid):
    return store.con.execute(
        "select count(*) from daily_values where run_id = ? and component_id = ?", [run_id, cid]
    ).fetchone()[0]


# ---- batching and ranges -----------------------------------------------------


def test_batches_respect_batch_size(store):
    fake = fake_for("dv_1", metric_rows(44), custom_dims()[1:])  # 44 metrics and Page
    run_fetch(fake, store, opts(metric="metrics/visits"))
    sizes = sorted(len(metric_ids(b)) for b in fake.trend_bodies())
    # The probe (1), the pair's trend of Visits (1), then batches 20 + 20 + 3 of the metrics
    # after the probe's. Page is counted with a report of Page.
    assert sizes == [1, 1, 3, 20, 20]
    # the probe is always the first call, and it holds the first column. Every metric is
    # asked for exactly once.
    assert metric_ids(fake.trend_bodies()[0]) == ["metrics/m1"]
    every = [i for b in fake.trend_bodies() for i in metric_ids(b)]
    assert sorted(i for i in every if i.startswith("metrics/m")) == sorted(
        f"metrics/m{n}" for n in range(1, 45)
    )


def test_the_probe_answer_is_stored_as_the_first_columns_trend(store):
    fake = fake_for("dv_1", metric_rows(3), custom_dims())
    rid = run_fetch(fake, store, opts())
    probe = fake.trend_bodies()[0]
    assert is_anomaly_trend(probe) and metric_ids(probe) == ["metrics/m1"]
    # The probe's body is the one that a batch of this column alone would send.
    assert probe == trend_body(
        "dv_1", W.trend_range(), [Column("metrics/m1", "metrics/m1")], None, True
    )
    assert values_for(store, rid, "metrics/m1") == 92
    assert sum(b == probe for b in fake.posted()) == 1
    assert store.get_run(rid)["status"] == "ok"


def test_a_probe_answer_that_cannot_be_read_is_an_issue_of_its_column(store):
    fake = fake_for(
        "dv_1",
        metric_rows(3),
        custom_dims(),
        posts=[(lambda b: is_trend(b) and metric_ids(b) == ["metrics/m1"], {"rows": "x"})],
    )
    rid = run_fetch(fake, store, opts())
    assert [(r[1], r[2]) for r in issues(store, rid)] == [("metrics/m1", "invalid_response")]
    assert values_for(store, rid, "metrics/m2") == 92


def test_without_anomaly_detection_the_first_column_is_asked_for_again(store):
    denied = ApiError(403, "anomaly detection not allowed", "invalid_access")
    fake = fake_for("dv_1", metric_rows(3), custom_dims(), posts=[(is_anomaly_trend, denied)])
    rid = run_fetch(fake, store, opts())
    batch = fake.trend_bodies()[1]
    assert not is_anomaly_trend(batch) and metric_ids(batch)[0] == "metrics/m1"
    assert values_for(store, rid, "metrics/m1") == 92


def test_trend_bodies_use_full_window(store):
    fake = fake_for("dv_1", metric_rows(3), custom_dims())
    run_fetch(fake, store, opts())
    trends = fake.trend_bodies() + [b for b in fake.posted() if is_instances(b)]
    assert len(trends) >= 5
    assert all(date_range(b) == W.trend_range() for b in trends)
    assert W.trend_range() == "2026-08-08T00:00:00.000/2026-11-08T00:00:00.000"


def test_values_stored_and_status_ok(store):
    fake = fake_for("dv_1", metric_rows(2), custom_dims())
    rid = run_fetch(fake, store, opts())
    days = 92  # today-91 .. today, today fetched too
    for cid in [
        "metrics/m1",
        "metrics/m2",
        "variables/channel",
        "variables/page",
        "individual/1",
    ]:
        assert values_for(store, rid, cid) == days
    assert issues(store, rid) == []
    assert store.get_run(rid)["status"] == "ok"
    comp_ids = {
        r[0]
        for r in store.con.execute(
            "select component_id from components where run_id = ?", [rid]
        ).fetchall()
    }
    assert "individual" not in comp_ids
    assert {"metrics/m1", "variables/channel", "variables/page"} <= comp_ids


# ---- anomaly probe (Review Focus 3) ------------------------------------------


def test_anomaly_not_allowed_continues(store):
    denied = ApiError(403, "anomaly detection not allowed", "invalid_access")
    fake = fake_for("dv_1", metric_rows(3), custom_dims(), posts=[(is_anomaly_trend, denied)])
    run_id = run_fetch(fake, store, opts())
    assert issue_codes(store, run_id) == {"anomaly_not_allowed"}
    ((scope, _cid, _code, msg),) = issues(store, run_id)
    assert scope == "permissions" and msg
    trends = fake.trend_bodies()
    assert sum(1 for b in trends if is_anomaly_trend(b)) == 1  # never retried
    later_trend_bodies = trends[1:]
    assert later_trend_bodies
    assert all(b["settings"]["includeAnomalyDetection"] is False for b in later_trend_bodies)
    assert values_for(store, run_id, "metrics/m1") == 92
    assert store.get_run(run_id)["status"] == "partial"


def test_anomaly_allowed_keeps_anomaly_on(store):
    fake = fake_for("dv_1", metric_rows(3), custom_dims())
    run_fetch(fake, store, opts())
    assert all(b["settings"]["includeAnomalyDetection"] is True for b in fake.trend_bodies())


def test_probe_anomaly_reraises_other_errors():
    boom = ApiError(500, "server", "server_error")
    fake = FakeClient(posts=[(is_trend, boom)])
    with pytest.raises(ApiError):
        probe_anomaly(fake, "dv_1", W, Column("metrics/a", "metrics/a"))
    deny = FakeClient(posts=[(is_trend, ApiError(403, "no", "invalid_access"))])
    assert probe_anomaly(deny, "dv_1", W, Column("metrics/a", "metrics/a"), "seg") is False
    body = deny.posted()[0]
    assert body["settings"]["includeAnomalyDetection"] is True
    assert body["globalFilters"][-1] == {"type": "segment", "segmentId": "seg"}
    assert probe_anomaly(FakeClient(), "dv_1", W, Column("metrics/a", "metrics/a")) is True


# ---- permission gaps (Review Focus 1) ----------------------------------------


def test_column_errors_become_issues_not_zeros(store):
    def respond(body):
        ids = metric_ids(body)
        errs = {i: "unauthorized_metric" for i, m in enumerate(ids) if m == "metrics/m2"}
        return trend_response(body, value=7.0, column_errors=errs)

    fake = fake_for("dv_1", metric_rows(3), custom_dims(), posts=[(is_trend, respond)])
    rid = run_fetch(fake, store, opts())
    assert values_for(store, rid, "metrics/m2") == 0
    zeros = store.con.execute(
        "select count(*) from daily_values where run_id = ? and value = 0", [rid]
    ).fetchone()[0]
    assert zeros == 0
    assert values_for(store, rid, "metrics/m1") == 92
    rows = [r for r in issues(store, rid) if r[0] == "column"]
    assert [(r[1], r[2]) for r in rows] == [("metrics/m2", "unauthorized_metric")]
    assert store.get_run(rid)["status"] == "partial"


def after_probe(pred):
    """Wrap a predicate so it never matches the first trend body (the anomaly probe)."""
    seen = []

    def wrapped(body):
        if is_trend(body) and not seen:
            seen.append(body)
            return False
        return pred(body)

    return wrapped


def test_batch_api_error_one_issue_per_column(store):
    @after_probe
    def failing_batch(body):
        return is_trend(body) and "metrics/m2" in metric_ids(body)

    fake = fake_for(
        "dv_1",
        metric_rows(3),
        custom_dims(),
        posts=[(failing_batch, ApiError(400, "bad request", "invalid_request"))],
    )
    rid = run_fetch(fake, store, opts(batch_size=2))
    col_issues = [(r[1], r[2]) for r in issues(store, rid) if r[0] == "column"]
    # catalog order: m1, m2, m3, channel, page. The probe holds m1, so the
    # batches are [m2, m3] and [channel, page], and the first one fails.
    assert col_issues == [
        ("metrics/m2", "invalid_request"),
        ("metrics/m3", "invalid_request"),
    ]
    assert values_for(store, rid, "metrics/m1") == 92
    assert values_for(store, rid, "variables/channel") == 92
    assert values_for(store, rid, "individual/1") == 92
    assert store.get_run(rid)["status"] == "partial"


def test_failed_when_no_values(store):
    fake = fake_for(
        "dv_1",
        metric_rows(2),
        custom_dims(),
        posts=[
            (lambda b: is_trend(b) or is_instances(b), ApiError(400, "nope", "invalid_request"))
        ],
    )
    rid = run_fetch(fake, store, opts())
    assert store.get_run(rid)["status"] == "failed"


def test_no_components_flagged(store):
    fake = fake_for("dv_1", [], [])
    rid = run_fetch(fake, store, opts())
    rows = [r for r in issues(store, rid) if r[2] == "no_components"]
    assert rows == [("permissions", None, "no_components", NO_COMPONENTS_MSG)]
    # No component was checked, so the run cannot be used.
    assert store.get_run(rid)["status"] == "failed"


def test_standard_components_alone_are_checked_without_an_issue(store):
    fake = fake_for("dv_1", restricted_metrics(), restricted_dimensions())
    rid = run_fetch(fake, store, opts())
    assert "no_components" not in issue_codes(store, rid)
    assert store.get_run(rid)["status"] == "ok"
    n = store.con.execute("select count(*) from components where run_id = ?", [rid]).fetchone()[0]
    assert n == len(restricted_metrics()) + len(restricted_dimensions())


# ---- individual component ----------------------------------------------------


def test_individual_requests(store):
    fake = fake_for("dv_1", metric_rows(1), custom_dims())
    rid = run_fetch(fake, store, opts(dimension="variables/page", metric="metrics/occurrences"))
    ranked = [b for b in fake.posted() if not is_trend(b) and not is_instances(b)]
    # The two top 100 lists. CJA has no browser or device tables.
    assert all(breakdown_dimension(b) is None for b in ranked)
    assert sorted(date_range(b) for b in ranked) == sorted(
        [W.yesterday_range(), W.historical_range()]
    )
    assert all(b["dimension"] == "variables/page" and b["settings"]["limit"] == 100 for b in ranked)
    assert all(b["settings"]["nonesBehavior"] == "return-nones" for b in ranked)
    # The pair's daily trend is a report of Page, like Page's own count, with no segment.
    pages = [b for b in fake.posted() if counted_dimension(b) == "variables/page"]
    assert len(pages) == 2 and pages[0] == pages[1]
    assert set(metric_ids(pages[0])) == {"metrics/occurrences"}
    assert len(metric_ids(pages[0])) == 92

    con = store.con
    periods = con.execute(
        "select period, count(*) from top_items where run_id = ? group by period order by period",
        [rid],
    ).fetchall()
    assert periods == [("current", 2), ("historical", 2)]


def is_historical(body):
    return not is_trend(body) and date_range(body) == W.historical_range()


def test_individual_failure_is_one_issue_and_continues(store):
    fake = fake_for(
        "dv_1",
        metric_rows(1),
        custom_dims(),
        posts=[(is_historical, ApiError(400, "denied", "unauthorized_dimension"))],
    )
    rid = run_fetch(fake, store, opts())
    ind = [r for r in issues(store, rid) if r[0] == "individual"]
    assert len(ind) == 1 and ind[0][2] == "unauthorized_dimension"
    assert values_for(store, rid, "individual/1") == 92
    periods = store.con.execute(
        "select distinct period from top_items where run_id = ?", [rid]
    ).fetchall()
    assert periods == [("current",)]


# ---- read-only and today -----------------------------------------------------


def test_only_reports_endpoint_posted(store):
    fake = fake_for("dv_1", metric_rows(3), custom_dims())
    run_fetch(fake, store, opts())
    methods = {m for m, _, _ in fake.calls}
    assert methods == {"GET", "POST"}
    assert all(p.endswith("/reports") for m, p, _ in fake.calls if m == "POST")


def test_today_uses_data_view_zone_via_now(store):
    fake = fake_for("dv_1", metric_rows(1), custom_dims(), tz="US/Pacific")
    now = datetime(2026, 11, 8, 3, 0, tzinfo=UTC)  # 19:00 on Nov 7 in Pacific
    rid = run_fetch(fake, store, RunOptions(data_view_id="dv_1"), now=lambda: now)
    run = store.get_run(rid)
    [pair] = store.list_pairs(rid)
    assert (pair["pair"], pair["dimension"], pair["metric"]) == (
        1,
        "variables/page",
        "metrics/occurrences",
    )
    assert (pair["dimension_name"], pair["metric_name"]) == ("Page", "Occurrences")
    assert run["today"] == TODAY
    assert run["timezone"] == "US/Pacific" and run["data_view_name"] == "Test Data view"
    assert all(date_range(b) == W.trend_range() for b in fake.trend_bodies())


def test_a_date_after_the_data_views_today_is_refused(store):
    # 19:00 on Nov 7 in Pacific. Nov 7 has not ended, and Nov 8 has not begun.
    now = datetime(2026, 11, 8, 3, 0, tzinfo=UTC)
    fake = fake_for("dv_1", metric_rows(1), custom_dims(), tz="US/Pacific")
    with pytest.raises(ConfigError) as e:
        run_fetch(fake, store, opts(today=date(2026, 11, 8)), now=lambda: now)
    assert str(e.value) == (
        "The date 2026-11-08 is after today in the data view's time zone (US/Pacific), "
        "which is 2026-11-07. Give a date up to 2026-11-07."
    )
    assert store.list_runs() == [] and fake.posted() == []
    # Today in the data view's time zone is allowed. Its last full day is yesterday.
    rid = run_fetch(fake, store, opts(today=date(2026, 11, 7)), now=lambda: now)
    assert store.get_run(rid)["today"] == date(2026, 11, 7)


def test_a_given_date_makes_a_run_when_the_time_zone_is_not_known(store):
    # e.g., a computer without the time zone data. The message for it names --date as the way out.
    fake = fake_for("dv_1", metric_rows(1), custom_dims(), tz="Nowhere/Unknown")
    with pytest.raises(ConfigError, match="which this computer does not know"):
        run_fetch(fake, store, RunOptions(data_view_id="dv_1"))
    assert store.list_runs() == []
    rid = run_fetch(fake, store, opts())
    run = store.get_run(rid)
    assert (run["today"], run["timezone"], run["status"]) == (TODAY, "Nowhere/Unknown", "ok")


def test_fetch_catalog_calls():
    fake = fake_for("dv_1", metric_rows(1), custom_dims())
    catalog, data_view = fetch_catalog(fake, "dv_1")
    from chd.lookup import COMPONENT_EXPANSION, DIMENSION_ONLY_EXPANSION, PAGE_SIZE

    assert data_view["timezoneDesignator"] == "US/Pacific"
    assert {c.id for c in catalog} == {"metrics/m1", "variables/channel", "variables/page"}
    paged = {"includeType": "hidden", "limit": PAGE_SIZE, "page": 0}
    assert fake.calls == [
        ("GET", "/data/dataviews/dv_1", {"expansion": DATA_VIEW_EXPANSION}),
        (
            "GET",
            "/data/dataviews/dv_1/metrics",
            {**paged, "expansion": COMPONENT_EXPANSION},
        ),
        (
            "GET",
            "/data/dataviews/dv_1/dimensions",
            {**paged, "expansion": COMPONENT_EXPANSION + DIMENSION_ONLY_EXPANSION},
        ),
    ]
    # The metric list answers HTTP 400 to the two fields that only dimensions have.
    for field in DIMENSION_ONLY_EXPANSION.strip(",").split(","):
        assert field not in fake.calls[1][2]["expansion"]


def test_fetch_catalog_reads_every_page_of_a_component_list():
    def pages(params):
        page = params["page"]
        rows = [{"id": f"metrics/m{page}", "name": f"M{page}"}]
        return {"content": rows, "lastPage": page == 2, "totalPages": 3}

    fake = fake_for("dv_1", [], [])
    fake.gets["/data/dataviews/dv_1/metrics"] = pages
    catalog, _ = fetch_catalog(fake, "dv_1")
    assert [c.id for c in catalog] == ["metrics/m0", "metrics/m1", "metrics/m2"]


def test_segment_passed_everywhere(store):
    fake = fake_for("dv_1", metric_rows(1), custom_dims())
    run_fetch(fake, store, opts(segment_id="s300"))
    assert all(
        {"type": "segment", "segmentId": "s300"} in b["globalFilters"] for b in fake.posted()
    )


def _probe_failure_run(store, responder):
    fake = fake_for("dv_1", metric_rows(3), custom_dims(), posts=[(is_anomaly_trend, responder)])
    rid = run_fetch(fake, store, opts())
    return fake, rid


def _assert_probe_failed_and_continued(store, fake, rid):
    rows = [r for r in issues(store, rid) if r[2] == "anomaly_probe_failed"]
    assert len(rows) == 1
    scope, cid, _code, msg = rows[0]
    assert scope == "permissions" and cid is None
    assert "anomaly detection" in msg.lower() and "http" not in msg.lower()
    assert issue_codes(store, rid) == {"anomaly_probe_failed"}
    later = fake.trend_bodies()[1:]
    assert later and all(b["settings"]["includeAnomalyDetection"] is False for b in later)
    assert values_for(store, rid, "metrics/m1") == 92
    assert store.get_run(rid)["status"] == "partial"


def test_probe_server_error_is_issue_and_run_continues(store):
    fake, rid = _probe_failure_run(store, ApiError(500, "down", "server_error"))
    _assert_probe_failed_and_continued(store, fake, rid)


def test_probe_timeout_is_issue_and_run_continues(store):
    import requests

    def raise_timeout(body):
        raise requests.Timeout("read timed out")

    fake, rid = _probe_failure_run(store, raise_timeout)
    _assert_probe_failed_and_continued(store, fake, rid)
    (msg,) = [r[3] for r in issues(store, rid)]
    assert "Timeout" in msg


# ---- empty Individual results (spec section 7) -------------------------------


@pytest.mark.parametrize(
    "kind, pred, phrase",
    [
        (
            "current",
            lambda b: (
                not is_trend(b)
                and breakdown_dimension(b) is None
                and date_range(b) == W.yesterday_range()
            ),
            "Top 100 values for yesterday",
        ),
        (
            "historical",
            lambda b: (
                not is_trend(b)
                and breakdown_dimension(b) is None
                and date_range(b) == W.historical_range()
            ),
            "Top 100 values for the previous 90 days",
        ),
    ],
)
def test_empty_individual_result_is_no_rows_issue(store, kind, pred, phrase):
    empty = {"rows": [], "totalElements": 0, "summaryData": {"totals": [0.0] * 5}}
    fake = fake_for("dv_1", metric_rows(1), custom_dims(), posts=[(pred, empty)])
    rid = run_fetch(fake, store, opts())
    ind = [r for r in issues(store, rid) if r[0] == "individual"]
    assert [(r[1], r[2]) for r in ind] == [("individual/1", "no_rows")]
    msg = ind[0][3]
    assert msg.startswith(phrase + " (Page by Occurrences): no rows came back.")
    assert "product profile may hide this dimension" in msg
    assert store.get_run(rid)["status"] == "partial"


def test_a_pair_trend_of_the_wrong_shape_is_an_issue_of_the_pair(store):
    # A report of a dimension always has a total for each day, also of 0. An answer without
    # them cannot be read. custom_dims()[:1] leaves Page out of the catalog, so only the pair
    # counts it.
    empty = {"rows": [], "totalElements": 0}
    fake = fake_for(
        "dv_1",
        metric_rows(1),
        custom_dims()[:1],
        posts=[(lambda b: counted_dimension(b) == "variables/page", empty)],
    )
    rid = run_fetch(fake, store, opts())
    ind = [r for r in issues(store, rid) if r[0] == "individual"]
    assert [(r[2], r[3]) for r in ind] == [
        ("invalid_response", f"Daily trend (Page by Occurrences): {MALFORMED}")
    ]
    assert values_for(store, rid, "individual/1") == 0


def test_individual_with_rows_has_no_issue(store):
    fake = fake_for("dv_1", metric_rows(1), custom_dims())
    rid = run_fetch(fake, store, opts())
    assert [r for r in issues(store, rid) if r[0] == "individual"] == []


def test_network_error_in_one_batch_continues(store):
    import requests

    @after_probe
    def timed_out_batch(body):
        return is_trend(body) and "metrics/m2" in metric_ids(body)

    def raise_timeout(body):
        raise requests.Timeout("read timed out")

    fake = fake_for("dv_1", metric_rows(3), custom_dims(), posts=[(timed_out_batch, raise_timeout)])
    rid = run_fetch(fake, store, opts(batch_size=2))
    col_issues = [(r[1], r[2]) for r in issues(store, rid) if r[0] == "column"]
    assert col_issues == [("metrics/m2", "network_error"), ("metrics/m3", "network_error")]
    for cid in ["metrics/m1", "variables/channel", "variables/page", "individual/1"]:
        assert values_for(store, rid, cid) == 92
    assert store.get_run(rid)["status"] == "partial"


def test_a_temporary_sign_in_problem_in_one_batch_continues(store):
    from chd.api.auth import SignInUnavailable

    @after_probe
    def renewal_fails(body):
        return is_trend(body) and "metrics/m2" in metric_ids(body)

    def raise_unavailable(body):
        raise SignInUnavailable("Adobe's sign-in service is busy.")

    fake = fake_for(
        "dv_1", metric_rows(3), custom_dims(), posts=[(renewal_fails, raise_unavailable)]
    )
    rid = run_fetch(fake, store, opts(batch_size=2))
    col_issues = [(r[1], r[2]) for r in issues(store, rid) if r[0] == "column"]
    assert col_issues == [
        ("metrics/m2", "sign_in_unavailable"),
        ("metrics/m3", "sign_in_unavailable"),
    ]
    for cid in ["metrics/m1", "variables/channel", "variables/page", "individual/1"]:
        assert values_for(store, rid, cid) == 92
    assert store.get_run(rid)["status"] == "partial"


def test_a_temporary_sign_in_problem_in_an_individual_request_is_one_issue(store):
    from chd.api.auth import SignInUnavailable

    def raise_unavailable(body):
        raise SignInUnavailable("Adobe's sign-in service is busy.")

    fake = fake_for(
        "dv_1", metric_rows(1), custom_dims(), posts=[(is_historical, raise_unavailable)]
    )
    rid = run_fetch(fake, store, opts())
    ind = [r for r in issues(store, rid) if r[0] == "individual"]
    assert [(r[1], r[2]) for r in ind] == [("individual/1", "sign_in_unavailable")]
    assert "Top 100 values for the previous 90 days" in ind[0][3]
    assert store.get_run(rid)["status"] == "partial"


def test_a_temporary_sign_in_problem_in_the_probe_is_an_issue(store):
    from chd.api.auth import SignInUnavailable

    def raise_unavailable(body):
        raise SignInUnavailable("busy")

    fake, rid = _probe_failure_run(store, raise_unavailable)
    _assert_probe_failed_and_continued(store, fake, rid)


def test_network_error_in_individual_request_is_one_issue(store):
    import requests

    def raise_conn(body):
        raise requests.ConnectionError("connection reset")

    fake = fake_for("dv_1", metric_rows(1), custom_dims(), posts=[(is_historical, raise_conn)])
    rid = run_fetch(fake, store, opts())
    ind = [r for r in issues(store, rid) if r[0] == "individual"]
    assert [(r[1], r[2]) for r in ind] == [("individual/1", "network_error")]
    assert values_for(store, rid, "individual/1") == 92
    assert store.get_run(rid)["status"] == "partial"


def test_run_stores_metric_types_and_no_currency(tmp_path):
    # The CJA API names no currency for a data view or a metric, so a run stores none.
    from fakes import data_view as fake_data_view

    metrics = [{"id": "metrics/m1", "name": "Rev", "type": "currency"}]
    fake = fake_for("dv_1", metrics, custom_dims())
    fake.gets["/data/dataviews/dv_1"] = {**fake_data_view(), "currency": "EUR"}
    store = Store.open(tmp_path / "c.duckdb")
    rid = run_fetch(fake, store, RunOptions(data_view_id="dv_1", today=date(2026, 11, 7)))
    assert "currency" not in store.get_run(rid)
    row = store.con.execute(
        "select metric_type from components where component_id = 'metrics/m1'"
    ).fetchone()
    assert row == ("currency",)


def test_add_pair_fetches_three_requests_for_the_same_run(store):
    from chd.fetch import add_pair

    fake = fake_for("dv_1", metric_rows(2), custom_dims())
    rid = run_fetch(fake, store, opts(segment_id="seg9"))
    before = len(fake.posted())
    pair, problems = add_pair(
        fake, store, rid, "variables/search.term", "metrics/cartadds", "Search", "Carts", "int"
    )
    assert (pair, problems) == (2, 0)
    new = fake.posted()[before:]
    assert len(new) == 3
    assert all("metrics/cartadds" in str(b) for b in new)
    assert sum("variables/search.term" in str(b) for b in new) == 2
    # The same segment and dates as the run.
    assert all({"type": "segment", "segmentId": "seg9"} in b["globalFilters"] for b in new)
    # A metric other than Occurrences has the daily trend of the metric alone. It may count a
    # session or a person over events with and without a value of the dimension.
    trend = [b for b in new if is_trend(b)]
    assert len(trend) == 1 and date_range(trend[0]) == W.trend_range()
    assert metric_ids(trend[0]) == ["metrics/cartadds"] and is_anomaly_trend(trend[0])
    assert values_for(store, rid, "individual/2") == 92
    assert [p["pair"] for p in store.list_pairs(rid)] == [1, 2]
    assert (
        store.con.execute(
            "select count(*) from top_items where run_id = ? and pair = 2", [rid]
        ).fetchone()[0]
        > 0
    )


def test_add_pair_without_anomaly_access_skips_anomaly(store):
    from chd.fetch import add_pair

    fake = fake_for(
        "dv_1",
        metric_rows(2),
        custom_dims(),
        posts=[(is_anomaly_trend, ApiError(403, "no", "invalid_access"))],
    )
    rid = run_fetch(fake, store, opts())
    fake.posts = []
    before = len(fake.posted())
    add_pair(fake, store, rid, "variables/campaign", "metrics/orders")
    trend = [b for b in fake.posted()[before:] if is_trend(b)]
    assert len(trend) == 1 and not is_anomaly_trend(trend[0])


def test_a_pair_with_occurrences_counts_the_instances_with_the_name_of_no_value(store):
    # The data view names the item without a value "Unspecified". add_pair reads the name from
    # the list of dimensions, so the pair's trend leaves that item out.
    from chd.fetch import add_pair

    dims = [
        *custom_dims(),
        {
            "id": "variables/duration",
            "name": "Duration",
            "type": "int",
            "noValueOptionsSetting": {"customNoneValue": "Unspecified"},
        },
    ]
    fake = fake_for(
        "dv_1",
        metric_rows(2),
        dims,
        posts=[
            (
                lambda b: counted_dimension(b) == "variables/duration",
                lambda b: instances_response(b, total=10.0, none=4.0, label="Unspecified"),
            )
        ],
    )
    rid = run_fetch(fake, store, opts(selection=Selection(exclude=["variables/duration"])))
    before = len(fake.posted())
    assert add_pair(fake, store, rid, "variables/duration", "metrics/occurrences") == (2, 0)
    (trend,) = [b for b in fake.posted()[before:] if is_instances(b)]
    assert trend["search"] == {"itemIds": ["9223372036854775808", "0"]}
    got = store.con.execute(
        "SELECT DISTINCT value FROM daily_values WHERE run_id = ? AND component_id = ?",
        [rid, "individual/2"],
    ).fetchall()
    assert got == [(6.0,)]


def test_the_pair_of_a_run_reads_the_name_of_no_value_when_its_dimension_is_left_out(store):
    dims = [
        {"id": "variables/channel", "name": "Channel"},
        {
            "id": "variables/page",
            "name": "Page",
            "noValueOptionsSetting": {"customNoneValue": "Unspecified"},
        },
    ]
    fake = fake_for(
        "dv_1",
        metric_rows(1),
        dims,
        posts=[
            (
                lambda b: counted_dimension(b) == "variables/page",
                lambda b: instances_response(b, total=10.0, none=3.0, label="Unspecified"),
            )
        ],
    )
    rid = run_fetch(fake, store, opts(selection=Selection(exclude=["variables/page"])))
    (trend,) = [b for b in fake.posted() if counted_dimension(b) == "variables/page"]
    assert trend["search"] == {"itemIds": ["Unspecified", "No value"]}
    assert values_for(store, rid, "individual/1") == 92
    assert store.con.execute(
        "SELECT min(value), max(value) FROM daily_values WHERE run_id = ? AND component_id = ?",
        [rid, "individual/1"],
    ).fetchone() == (7.0, 7.0)


def test_the_pair_uses_no_value_when_the_list_of_dimensions_cannot_be_read(store):
    from chd.fetch import pair_dimension_column

    fake = fake_for("dv_1", [], [])
    fake.gets["/data/dataviews/dv_1/dimensions"] = ApiError(500, "down", None)
    col = pair_dimension_column(fake, "dv_1", "variables/page")
    assert (col.none_label, col.none_ids) == ("No value", ("No value",))


def test_a_run_without_metrics_still_tests_anomaly_detection(tmp_path):
    # With only dimensions, the probe asks for Occurrences, so the trends of the datasets do
    # not ask for anomaly detection that the credential may not use.
    fake = _with_datasets()
    fake.posts.insert(0, (is_anomaly_trend, ApiError(403, "no", "invalid_access")))
    store = Store.open(tmp_path / "t.duckdb")
    opts_ = RunOptions("dv_1", today=TODAY, selection=Selection(include=["variables/*"]))
    rid = run_fetch(fake, store, opts_)
    assert "anomaly_not_allowed" in store.issue_codes(rid)
    datasets = [b for b in fake.trend_bodies() if "breakdown" in json.dumps(b)]
    assert datasets and not any(is_anomaly_trend(b) for b in datasets)
    # The probe's answer is not stored, because Occurrences was not selected.
    assert values_for(store, rid, "metrics/occurrences") == 0


def test_add_pair_problems_make_an_ok_run_partial(store):
    from chd.fetch import add_pair

    fake = fake_for("dv_1", metric_rows(2), custom_dims())
    rid = run_fetch(fake, store, opts())
    assert store.get_run(rid)["status"] == "ok"
    fake.posts = [(lambda b: "metrics/orders" in str(b), ApiError(400, "bad", "invalid_dimension"))]
    _pair, problems = add_pair(
        fake, store, rid, "variables/region", "metrics/orders", "Five", "Orders"
    )
    assert problems == 3 and store.get_run(rid)["status"] == "partial"
    ind = [r for r in issues(store, rid) if r[1] == "individual/2"]
    assert len(ind) == 3 and all("(Five by Orders)" in r[3] for r in ind)


def _is_pair_trend(body):
    """The daily trend of the default pair: the instances of Page. custom_dims()[:1] leaves
    Page out of the catalog, so only the pair counts it."""
    return counted_dimension(body) == "variables/page"


def test_a_run_whose_only_values_are_the_pair_trend_is_failed(store):
    # Every component batch and the probe fail. Only the pair's daily trend comes back, so no
    # component was checked and the run must not read as one that the alerts can use.
    fake = fake_for(
        "dv_1",
        metric_rows(40),
        custom_dims()[:1],
        posts=[(_is_pair_trend, instances_response)],
        default_post=ApiError(500, "down"),
    )
    rid = run_fetch(fake, store, opts())
    assert values_for(store, rid, "individual/1") == 92
    assert store.get_run(rid)["status"] == "failed"
    assert store.con.execute("select count(*) from latest_runs").fetchone()[0] == 0


def test_add_pair_with_data_keeps_a_failed_run_failed(store):
    # The run has no component value. A pair with data does not check any component, so the
    # run stays failed.
    from chd.fetch import add_pair

    rid = run_fetch(
        fake_for("dv_1", metric_rows(1), custom_dims(), default_post=ApiError(500, "down")),
        store,
        opts(),
    )
    assert store.get_run(rid)["status"] == "failed"
    assert add_pair(
        fake_for("dv_1", metric_rows(1), custom_dims()),
        store,
        rid,
        "variables/campaign",
        "metrics/orders",
    ) == (2, 0)
    assert values_for(store, rid, "individual/2") == 92
    assert store.get_run(rid)["status"] == "failed"


def test_add_pair_with_only_column_errors_keeps_a_failed_run_failed(store):
    from fakes import trend_response

    from chd.fetch import add_pair

    down = fake_for("dv_1", metric_rows(1), custom_dims(), default_post=ApiError(500, "down"))
    rid = run_fetch(down, store, opts())
    # Only the trend answers, and its one column has an error.
    down.posts = [(is_trend, lambda b: trend_response(b, column_errors={0: "unauthorized"}))]
    _pair, problems = add_pair(down, store, rid, "variables/campaign", "metrics/orders")
    assert problems == 3 and store.get_run(rid)["status"] == "failed"


def test_add_pair_without_data_keeps_a_failed_run_failed(store):
    from chd.fetch import add_pair

    down = fake_for("dv_1", metric_rows(1), custom_dims(), default_post=ApiError(500, "down"))
    rid = run_fetch(down, store, opts())
    _pair, problems = add_pair(down, store, rid, "variables/campaign", "metrics/orders")
    assert problems == 3 and store.get_run(rid)["status"] == "failed"


def test_add_pair_can_try_again_a_pair_that_stored_nothing(store):
    # A run stores its first pair before any data comes back. When the run fails, the same
    # dimension and metric can be tried again, and the empty pair makes way for the new one.
    from chd.fetch import add_pair

    down = fake_for("dv_1", metric_rows(1), custom_dims(), default_post=ApiError(500, "down"))
    rid = run_fetch(down, store, opts())
    assert store.get_run(rid)["status"] == "failed"
    assert any(r[1] == "individual/1" for r in issues(store, rid))
    fake = fake_for("dv_1", metric_rows(1), custom_dims())
    assert add_pair(
        fake, store, rid, "variables/page", "metrics/occurrences", "Page", "Occurrences"
    ) == (2, 0)
    pairs = [(p["pair"], p["dimension"], p["metric"]) for p in store.list_pairs(rid)]
    assert pairs == [(2, "variables/page", "metrics/occurrences")]
    assert not any(r[1] == "individual/1" for r in issues(store, rid))
    assert values_for(store, rid, "individual/2") == 92
    assert store.get_run(rid)["status"] == "failed"
    # Now the pair holds data, so it is refused like any other pair that is there.
    with pytest.raises(ConfigError, match="already holds Page by Occurrences"):
        add_pair(fake, store, rid, "variables/page", "metrics/occurrences")


def test_add_pair_keeps_the_empty_pair_when_the_new_try_stops(store):
    from chd.api.auth import SignInError
    from chd.fetch import add_pair

    down = fake_for("dv_1", metric_rows(1), custom_dims(), default_post=ApiError(500, "down"))
    rid = run_fetch(down, store, opts())

    def stop(body):
        raise SignInError("Sign-in failed: the client secret is wrong.")

    with pytest.raises(SignInError):
        add_pair(
            fake_for("dv_1", metric_rows(1), custom_dims(), default_post=stop),
            store,
            rid,
            "variables/page",
            "metrics/occurrences",
        )
    assert [p["pair"] for p in store.list_pairs(rid)] == [1]
    assert any(r[1] == "individual/1" for r in issues(store, rid))


def _interrupted_run(store, error=KeyboardInterrupt):
    """A run of 11 components that stops with Ctrl-C, or the error, while a later trend batch is
    read."""
    from fakes import auto_response

    def post(body):
        if is_trend(body) and "metrics/m7" in metric_ids(body):
            raise error
        return auto_response(body)

    fake = fake_for("dv_1", metric_rows(10), custom_dims()[1:], default_post=post)
    with pytest.raises(error):
        run_fetch(fake, store, opts(batch_size=5, workers=1))
    return store.list_runs()[0]["run_id"]


def test_an_interrupted_run_names_each_component_it_did_not_read(store):
    from chd.fetch import INTERRUPTED_MESSAGE

    rid = _interrupted_run(store)
    assert store.get_run(rid)["status"] == "failed"
    read = {
        r[0]
        for r in store.con.execute(
            "select distinct component_id from daily_values where run_id = ?", [rid]
        ).fetchall()
    }
    stopped = [r for r in issues(store, rid) if r[2] == "interrupted"]
    unread = {r[1] for r in stopped if r[0] == "column"}
    catalog = {
        r[0]
        for r in store.con.execute(
            "select component_id from components where run_id = ?", [rid]
        ).fetchall()
    }
    assert len(catalog) == 11 and read and unread
    assert read | unread == catalog and not read & unread
    assert {r[3] for r in stopped if r[0] == "column"} == {INTERRUPTED_MESSAGE}
    # The pair is read last, so it did not finish either.
    assert [(r[0], r[1]) for r in stopped if r[0] != "column"] == [("individual", "individual/1")]


@pytest.mark.parametrize("error", [KeyboardInterrupt, RuntimeError])
def test_a_run_that_stopped_part_way_holds_values_and_gets_the_failed_warning(store, error):
    # A run is "failed" also when it read values and then stopped, e.g., on Ctrl-C or after a
    # sign-in error. The report warns that some components may not have been read.
    from chd.render.html import UNFINISHED_NOTES, render_html
    from chd.summary import build_view

    rid = _interrupted_run(store, error)
    assert store.get_run(rid)["status"] == "failed"
    [(values,)] = store.con.execute(
        "select count(*) from daily_values where run_id = ?", [rid]
    ).fetchall()
    assert values > 0
    html = render_html(build_view(store, rid))
    assert UNFINISHED_NOTES["failed"] in html and 'id="unfinished-run"' in html


def test_add_pair_keeps_an_interrupted_run_failed(store):
    # The run lacks components without a word about why they are missing, so a pair added
    # later must not make it a run that the report and the alerts use.
    from chd.fetch import add_pair

    rid = _interrupted_run(store)
    fake = fake_for("dv_1", metric_rows(10), custom_dims()[1:])
    assert add_pair(fake, store, rid, "variables/campaign", "metrics/orders") == (2, 0)
    assert store.get_run(rid)["status"] == "failed"
    assert add_pair(fake, store, rid, "variables/page", "metrics/occurrences") == (3, 0)
    assert store.get_run(rid)["status"] == "failed"
    assert store.con.execute("select count(*) from latest_runs").fetchone()[0] == 0


def test_a_run_that_stopped_in_its_pair_is_ok_once_the_pair_is_tried_again(store):
    from fakes import auto_response

    from chd.fetch import add_pair

    def post(body):
        # The pair's requests: the 2 top 100 lists and the report of Page. custom_dims()[:1]
        # leaves Page out of the catalog.
        if not is_trend(body) and counted_dimension(body) in (None, "variables/page"):
            raise KeyboardInterrupt
        return auto_response(body)

    with pytest.raises(KeyboardInterrupt):
        run_fetch(
            fake_for("dv_1", metric_rows(2), custom_dims()[:1], default_post=post), store, opts()
        )
    rid = store.list_runs()[0]["run_id"]
    assert store.get_run(rid)["status"] == "failed"
    assert [(r[1], r[2]) for r in issues(store, rid)] == [("individual/1", "interrupted")]
    fake = fake_for("dv_1", metric_rows(2), custom_dims())
    assert add_pair(fake, store, rid, "variables/page", "metrics/occurrences") == (2, 0)
    assert issues(store, rid) == []
    assert store.get_run(rid)["status"] == "ok"


def test_add_pair_makes_a_partial_run_ok_when_it_replaces_the_only_problem(store):
    from chd.fetch import add_pair

    def pair_request(body):
        # The 2 top 100 lists, and the report of Page. custom_dims()[:1] leaves Page out of
        # the catalog.
        return not is_trend(body) and counted_dimension(body) in (None, "variables/page")

    fake = fake_for(
        "dv_1", metric_rows(2), custom_dims()[:1], posts=[(pair_request, ApiError(500, "down"))]
    )
    rid = run_fetch(fake, store, opts())
    assert store.get_run(rid)["status"] == "partial"
    assert {r[1] for r in issues(store, rid)} == {"individual/1"} and len(issues(store, rid)) == 3
    fine = fake_for("dv_1", metric_rows(2), custom_dims())
    assert add_pair(fine, store, rid, "variables/page", "metrics/occurrences") == (2, 0)
    assert issues(store, rid) == []
    assert store.get_run(rid)["status"] == "ok"


def test_add_pair_keeps_a_partial_run_partial_while_other_problems_remain(store):
    from chd.fetch import add_pair

    fake = fake_for(
        "dv_1",
        metric_rows(2),
        custom_dims(),
        posts=[(is_anomaly_trend, ApiError(403, "no", "invalid_access"))],
    )
    rid = run_fetch(fake, store, opts())
    assert store.get_run(rid)["status"] == "partial"
    fake.posts = []
    assert add_pair(fake, store, rid, "variables/campaign", "metrics/orders") == (2, 0)
    assert store.get_run(rid)["status"] == "partial"


def test_add_pair_can_try_again_a_pair_whose_tables_came_back_empty(store):
    # The top 100 lists answer with no rows and a total of 0, and the other requests fail.
    # The pair holds no data, so the same pair can be tried again.
    from chd.fetch import add_pair

    def post(body):
        if not is_trend(body):
            return {"rows": [], "summaryData": {"totals": [0]}}
        raise ApiError(500, "down")

    rid = run_fetch(
        fake_for("dv_1", metric_rows(1), custom_dims(), default_post=post), store, opts()
    )
    assert store.get_run(rid)["status"] == "failed"
    fake = fake_for("dv_1", metric_rows(1), custom_dims())
    assert add_pair(fake, store, rid, "variables/page", "metrics/occurrences") == (2, 0)
    assert [p["pair"] for p in store.list_pairs(rid)] == [2]
    assert not any(r[1] == "individual/1" for r in issues(store, rid))


def test_add_pair_refuses_duplicates_and_running_runs(store):
    from chd.config import ConfigError
    from chd.fetch import add_pair

    fake = fake_for("dv_1", metric_rows(1), custom_dims())
    rid = run_fetch(fake, store, opts())
    with pytest.raises(ConfigError, match="already holds Page by Occurrences"):
        add_pair(fake, store, rid, "variables/page", "metrics/occurrences")
    store.set_status(rid, "running")
    with pytest.raises(ConfigError, match="still marked"):
        add_pair(fake, store, rid, "variables/campaign", "metrics/orders")


def test_add_pair_that_stops_part_way_can_be_tried_again(store):
    from chd.api.auth import SignInError
    from chd.fetch import add_pair

    fake = fake_for("dv_1", metric_rows(1), custom_dims())
    rid = run_fetch(fake, store, opts())

    def fail_after_some(body):
        # The historical top 100 fails after the current top 100 was stored.
        if is_historical(body):
            raise SignInError("sign-in renewal failed")
        return trend_response(body) if is_trend(body) else {"rows": [{"value": "x", "data": [1]}]}

    broken = fake_for("dv_1", metric_rows(1), custom_dims(), default_post=fail_after_some)
    with pytest.raises(SignInError):
        add_pair(broken, store, rid, "variables/campaign", "metrics/orders")
    assert [p["pair"] for p in store.list_pairs(rid)] == [1]
    count = store.con.execute("select count(*) from top_items where pair = 2").fetchone()[0]
    assert count == 0
    assert values_for(store, rid, "individual/2") == 0
    assert add_pair(fake, store, rid, "variables/campaign", "metrics/orders") == (2, 0)


def test_ctrl_c_drops_the_requests_that_have_not_started(store):
    import threading

    from fakes import auto_response

    # The probe and the first trend batch answer at once. Every later request waits until the
    # test lets it go, so at most one request is in flight when Ctrl-C comes.
    gate = threading.Event()
    answered = []

    def held(body):
        answered.append(1)
        if len(answered) > 2:
            gate.wait(10)
        return auto_response(body)

    fake = fake_for("dv_1", metric_rows(200), custom_dims(), default_post=held)

    def stop(message):
        if message.startswith("Daily trends"):
            raise KeyboardInterrupt

    try:
        with pytest.raises(KeyboardInterrupt):
            run_fetch(fake, store, opts(workers=1, batch_size=20), progress=stop)
    finally:
        gate.set()
    # 1 probe, 11 trend batches and 5 pair requests were queued. Only the probe, the first
    # batch and at most the one request that the worker had already taken were sent.
    assert 2 <= len(fake.posted()) <= 3
    assert store.list_runs()[0]["status"] == "failed"


def test_ctrl_c_stops_the_client_and_an_ordinary_error_does_not(store):
    """After Ctrl-C the workers must not keep trying. After an ordinary error the client stays
    usable, e.g., for the next data view of the same run."""
    stops = []
    for error in (KeyboardInterrupt, RuntimeError):
        fake = fake_for("dv_1", metric_rows(3), custom_dims())
        fake.stop = lambda: stops.append(1)

        def stop(message, error=error):
            if message.startswith("Daily trends"):
                raise error

        with pytest.raises(error):
            run_fetch(fake, store, opts(), progress=stop)
    assert stops == [1]


def test_a_batch_that_is_not_json_becomes_issues(store):
    from chd.api.client import NOT_JSON

    fake = fake_for(
        "dv_1",
        metric_rows(3),
        custom_dims(),
        posts=[(after_probe(is_trend), ApiError(200, NOT_JSON, "invalid_response"))],
    )
    rid = run_fetch(fake, store, opts())
    assert "invalid_response" in issue_codes(store, rid)


def test_a_batch_of_the_wrong_shape_becomes_issues_and_the_run_goes_on(store):
    """A 200 answer that is JSON but not a report must not end the run with an error trace."""
    bad = {"rows": [{"itemId": "x", "value": "garbage", "data": [1]}]}
    first_batch = after_probe(lambda b: is_trend(b) and "metrics/m2" in metric_ids(b))
    fake = fake_for("dv_1", metric_rows(3), custom_dims(), posts=[(first_batch, bad)])
    rid = run_fetch(fake, store, opts(batch_size=2))
    assert store.get_run(rid)["status"] == "partial"
    rows = store.con.execute(
        "SELECT component_id, message FROM issues WHERE run_id = ? AND code = 'invalid_response'",
        [rid],
    ).fetchall()
    assert rows and all(m == MALFORMED for _, m in rows)
    # The other batches were still stored.
    assert store.con.execute(
        "SELECT count(*) FROM daily_values WHERE run_id = ?", [rid]
    ).fetchone()[0]


def test_a_pair_answer_of_the_wrong_shape_becomes_an_issue(store):
    def match(body):
        return not is_trend(body)

    fake = fake_for(
        "dv_1", metric_rows(1), custom_dims(), posts=[(match, {"rows": [{"data": []}]})]
    )
    rid = run_fetch(fake, store, opts())
    assert store.get_run(rid)["status"] == "partial"
    messages = [
        m
        for (m,) in store.con.execute(
            "SELECT message FROM issues WHERE run_id = ? AND code = 'invalid_response'", [rid]
        ).fetchall()
    ]
    assert messages and all(m.endswith(MALFORMED) for m in messages)


def test_a_run_records_whether_date_was_given(store):
    fake = fake_for("dv_1", metric_rows(1), custom_dims())
    plain = run_fetch(fake, store, RunOptions(data_view_id="dv_1"))
    given = run_fetch(fake, store, RunOptions(data_view_id="dv_1", today=date(2026, 9, 16)))
    assert store.get_run(plain)["date_given"] is False
    assert store.get_run(given)["date_given"] is True


@pytest.mark.parametrize(
    ("path", "answer", "what"),
    [
        ("/data/dataviews/dv_1/metrics", [1], "the list of metrics"),
        ("/data/dataviews/dv_1/metrics", {"content": {}}, "the list of metrics"),
        ("/data/dataviews/dv_1/dimensions", "text", "the list of dimensions"),
        ("/data/dataviews/dv_1", [1], "the data view"),
        (
            "/data/dataviews/dv_1",
            {"name": "x", "timezoneDesignator": 5},
            "the data view's time zone",
        ),
        (
            "/data/dataviews/dv_1",
            {"name": "x", "timezoneDesignator": ["UTC"]},
            "the data view's time zone",
        ),
    ],
)
def test_an_answer_in_another_form_is_a_plain_error_and_stores_no_run(store, path, answer, what):
    client = fake_for("dv_1", metric_rows(2), custom_dims())
    client.gets[path] = answer
    with pytest.raises(ApiError) as e:
        run_fetch(client, store, opts())
    assert e.value.error_code == "invalid_response" and what in e.value.message
    assert store.list_runs() == []


def test_a_data_view_name_of_another_type_and_bad_entries_do_not_stop_a_run(store):
    bad = [{"name": "no id"}, "text", {"id": 5}]
    client = fake_for("dv_1", metric_rows(2) + bad, custom_dims() + bad)
    client.gets["/data/dataviews/dv_1"] = {"name": {"a": 1}, "timezoneDesignator": ""}
    run_id = run_fetch(client, store, opts())
    run = store.get_run(run_id)
    assert (run["status"], run["data_view_name"], run["timezone"]) == ("ok", "dv_1", "UTC")


def _with_connection(answer):
    """A fake whose data view names a connection, which answers with answer."""
    rows = [
        {"id": "metrics/m1", "name": "M1", "schemaPath": "m1", "dataSetIds": ["ds_a"]},
        {"id": "metrics/occurrences", "name": "Events", "sourceFieldType": "standard"},
    ]
    fake = fake_for(
        "dv_1",
        rows,
        [{"id": "variables/l", "name": "L", "schemaPath": "l", "dataSetIds": ["ds_b"]}],
    )
    fake.gets["/data/dataviews/dv_1"] = {
        **fake.gets["/data/dataviews/dv_1"],
        "parentDataGroupId": "dg_1",
    }
    fake.gets["/data/connections/dg_1"] = answer
    return fake


def test_the_connection_names_the_datasets_and_their_types():
    fake = _with_connection(
        {
            "dataSets": [
                {"dataSetId": "ds_a", "name": "Web", "type": "event"},
                {"dataSetId": "ds_b", "name": "Products", "type": "lookup"},
            ]
        }
    )
    found = read_catalog(fake, "dv_1")
    assert ("GET", "/data/connections/dg_1", {"expansion": "name,dataSets"}) in fake.calls
    assert found.datasets_read and found.requests == 4
    assert [g.title for g in found.groups] == [
        "Standard metrics",
        "Metrics from Web (event dataset)",
        "Dimensions from Products (lookup dataset)",
    ]
    tags = {c.id: (c.source, c.alerts) for c in found.components}
    assert tags["variables/l"] == ("lookup", False)
    assert tags["metrics/m1"] == ("event", True)


def test_a_connection_that_cannot_be_read_leaves_a_note_and_checks_every_component(tmp_path):
    fake = _with_connection(ApiError(403, "forbidden", "forbidden"))
    found = read_catalog(fake, "dv_1")
    assert not found.datasets_read and len(found.components) == 3
    assert "Metrics from ds_a" in [g.title for g in found.groups]
    store = Store.open(tmp_path / "t.duckdb")
    rid = run_fetch(fake, store, RunOptions("dv_1", today=date(2026, 11, 7)))
    assert NO_DATASET_NAMES in store.issue_codes(rid)
    # The note alone does not make the run partial.
    assert store.get_run(rid)["status"] == "ok"
    assert [g.title for g in store.run_groups(rid)] == [g.title for g in found.groups]


def test_the_selection_of_a_run_narrows_what_it_checks(tmp_path):
    fake = _with_connection({"dataSets": []})
    store = Store.open(tmp_path / "t.duckdb")
    opts = RunOptions("dv_1", today=date(2026, 11, 7), selection=Selection(exclude=["*m1"]))
    rid = run_fetch(fake, store, opts)
    ids = {
        r[0]
        for r in store.con.execute(
            "SELECT component_id FROM components WHERE run_id = ?", [rid]
        ).fetchall()
    }
    assert ids == {"metrics/occurrences", "variables/l"}


def test_a_refused_dimension_report_is_an_issue_of_that_dimension_alone(tmp_path):
    metrics = [{"id": f"metrics/m{i}", "name": f"M{i}", "type": "int"} for i in range(1, 4)]
    dims = [{"id": "variables/d1", "name": "D1"}, {"id": "variables/d2", "name": "D2"}]

    def answer(body):
        if body["dimension"] == "variables/d2":
            return instances_response(body, column_error="unauthorized_dimension")
        return instances_response(body, total=10.0, none=4.0)

    fake = fake_for("dv_1", metrics, dims, posts=[(is_instances, answer)])
    store = Store.open(tmp_path / "t.duckdb")
    rid = run_fetch(fake, store, RunOptions("dv_1", today=TODAY))
    got = dict(
        store.con.execute(
            "SELECT component_id, any_value(value) FROM daily_values WHERE run_id = ?"
            " AND component_id LIKE 'variables/%' GROUP BY 1",
            [rid],
        ).fetchall()
    )
    assert got == {"variables/d1": 6.0}
    refused = [r for r in issues(store, rid) if r[2] == "unauthorized_dimension"]
    assert [(r[0], r[1]) for r in refused] == [("column", "variables/d2")]
    # Every metric is still checked.
    assert all(values_for(store, rid, f"metrics/m{i}") == 92 for i in range(1, 4))


def test_no_request_of_a_run_holds_a_segment(tmp_path):
    # A live check on 2026-12-16 showed a credential that may not use segments: CJA refused
    # every segment that a request held, also one defined in the request. A run needs none.
    fake = fake_for("dv_1", restricted_metrics(), restricted_dimensions())
    store = Store.open(tmp_path / "t.duckdb")
    rid = run_fetch(fake, store, RunOptions("dv_1", today=TODAY))
    assert not any("segment" in json.dumps(b) for b in fake.posted())
    counted = {counted_dimension(b) for b in fake.posted()} - {None}
    dims = {
        r[0]
        for r in store.con.execute(
            "SELECT component_id FROM components WHERE run_id = ? AND kind = 'dimension'", [rid]
        ).fetchall()
    }
    assert counted == dims


def test_a_dimension_of_numbers_searches_for_the_ids_of_numbers(tmp_path):
    # A live check on 2026-12-16: a report of a dimension of numbers answers HTTP 400 to the
    # item ID "No value". Its item without a value has the ID 9223372036854775808 or 0.
    dims = [
        {"id": "variables/n", "name": "N", "type": "decimal"},
        {
            "id": "variables/s",
            "name": "S",
            "type": "string",
            "noValueOptionsSetting": {"customNoneValue": "Unspecified"},
        },
    ]
    fake = fake_for("dv_1", metric_rows(1), dims)
    run_fetch(fake, Store.open(tmp_path / "t.duckdb"), RunOptions("dv_1", today=TODAY))
    searches = {b["dimension"]: b["search"]["itemIds"] for b in fake.posted() if is_instances(b)}
    assert searches["variables/n"] == ["9223372036854775808", "0"]
    assert searches["variables/s"] == ["Unspecified", "No value"]


def test_a_batch_holds_at_most_5_derived_fields():
    from chd.fetch import _batches

    cols = [Column(f"metrics/m{i}", f"metrics/m{i}") for i in range(12)]
    derived = frozenset(f"metrics/m{i}" for i in (0, 2, 3, 4, 5, 6, 7, 10))
    got = [[c.component_id[9:] for c in b] for b in _batches(cols, 20, derived)]
    # The sixth derived field, m6, starts a new batch. The order stays.
    assert got == [["0", "1", "2", "3", "4", "5"], ["6", "7", "8", "9", "10", "11"]]
    assert [len(b) for b in _batches(cols, 5)] == [5, 5, 2]


def test_a_run_sends_no_request_with_more_than_5_derived_fields(tmp_path):
    # A live check on 2026-12-16: CJA refused a request that held 7 derived fields, and gave
    # each of its 20 columns the error invalid_data.
    metrics = [
        {"id": f"metrics/d{i}", "name": f"D{i}", "sourceFieldType": "derived"} for i in range(12)
    ] + [{"id": f"metrics/e{i}", "name": f"E{i}", "schemaPath": f"e{i}"} for i in range(8)]

    def answer(body):
        ids = metric_ids(body)
        if sum(i.startswith("metrics/d") for i in ids) > 5:
            raise ApiError(
                400, "Maximum of 5 metrics and dimensions from derived fields", "invalid_data"
            )
        return trend_response(body)

    fake = fake_for("dv_1", metrics, [], posts=[(is_trend, answer)])
    store = Store.open(tmp_path / "t.duckdb")
    rid = run_fetch(fake, store, RunOptions("dv_1", today=TODAY, batch_size=20))
    assert "invalid_data" not in store.issue_codes(rid)
    assert all(values_for(store, rid, m["id"]) == 92 for m in metrics)


def test_lag_days_moves_the_run_date_back(tmp_path):
    fake = fake_for("dv_1", restricted_metrics(), restricted_dimensions())
    store = Store.open(tmp_path / "t.duckdb")
    rid = run_fetch(fake, store, RunOptions("dv_1", today=TODAY, lag_days=2))
    run = store.get_run(rid)
    assert run["today"] == TODAY - timedelta(days=2) and run["lag_days"] == 2
    # The trends end on the new run date, as for a run made on that date.
    assert RunWindow.for_today(TODAY - timedelta(days=2)).trend_range() == date_range(
        fake.posted()[0]
    )


def _with_datasets(ranked=None, values=None):
    """A data view with the dataset ID dimension. Its ranked answer lists two datasets."""
    dims = [*restricted_dimensions(), {"id": "variables/platformdatasetid", "name": "Dataset ID"}]

    def is_datasets(body):
        return body.get("dimension") == "variables/platformdatasetid" and not is_instances(body)

    def trend(body):
        items = [
            next(
                (
                    f.get("itemId")
                    for f in body["metricContainer"].get("metricFilters", [])
                    if f["id"] in (m.get("filters") or []) and f["type"] == "breakdown"
                ),
                None,
            )
            for m in body["metricContainer"]["metrics"]
        ]
        per = values or {"7": 70.0, "9": 90.0}
        return trend_response(body, value=lambda i: per.get(items[i], 1.0))

    answer = (
        ranked
        if ranked is not None
        else (
            lambda b: (
                ranked_response(b, [("ds_a", 700.0), ("ds_b", 900.0), ("ds_none", 0.0)])
                | {
                    "rows": [
                        {"itemId": "7", "value": "ds_a", "data": [700.0]},
                        {"itemId": "9", "value": "ds_b", "data": [900.0]},
                        {"itemId": "0", "value": "ds_none", "data": [0.0]},
                    ]
                }
            )
        )
    )
    return fake_for(
        "dv_1", restricted_metrics(), dims, posts=[(is_datasets, answer), (is_trend, trend)]
    )


def test_a_run_counts_the_events_of_each_dataset(tmp_path):
    fake = _with_datasets()
    store = Store.open(tmp_path / "t.duckdb")
    rid = run_fetch(fake, store, RunOptions("dv_1", today=TODAY))
    got = dict(
        store.con.execute(
            "SELECT component_id, any_value(value) FROM daily_values WHERE run_id = ?"
            " AND component_id LIKE 'dataset/%' GROUP BY 1",
            [rid],
        ).fetchall()
    )
    # A dataset without events in the run's days gets no column.
    assert got == {"dataset/ds_a": 70.0, "dataset/ds_b": 90.0}
    ranked = next(b for b in fake.posted() if b["dimension"] == "variables/platformdatasetid")
    assert ranked["settings"]["limit"] == 200
    trend = next(
        b
        for b in fake.posted()
        if is_trend(b)
        and b["metricContainer"].get("metricFilters")
        and b["metricContainer"]["metricFilters"][0]["type"] == "breakdown"
    )
    assert trend["metricContainer"]["metricFilters"][0] == {
        "id": "f0",
        "type": "breakdown",
        "dimension": "variables/platformdatasetid",
        "itemId": "7",
    }
    assert store.get_run(rid)["status"] == "ok"


def test_without_the_dataset_dimension_a_run_counts_no_dataset(tmp_path):
    fake = fake_for("dv_1", restricted_metrics(), restricted_dimensions())
    store = Store.open(tmp_path / "t.duckdb")
    rid = run_fetch(fake, store, RunOptions("dv_1", today=TODAY))
    assert not any(b.get("dimension") == "variables/platformdatasetid" for b in fake.posted())
    n = store.con.execute(
        "SELECT count(*) FROM daily_values WHERE run_id = ? AND component_id LIKE 'dataset/%'",
        [rid],
    ).fetchone()[0]
    assert n == 0


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ApiError(500, "down", None), "http_500"),
        (ApiError(400, "no", "invalid_dimension"), "invalid_dimension"),
        ({"rows": [{"value": "x"}]}, "invalid_response"),
        ("sign_in", "sign_in_unavailable"),
        ("network", "network_error"),
    ],
)
def test_a_failed_list_of_datasets_records_an_issue(tmp_path, error, code):
    import requests

    from chd.api.auth import SignInUnavailable

    def raises(exc):
        def answer(body):
            raise exc

        return answer

    if error == "sign_in":
        error = raises(SignInUnavailable("Adobe's sign-in service is busy."))
    elif error == "network":
        error = raises(requests.ConnectionError("down"))
    fake = _with_datasets(ranked=error)
    store = Store.open(tmp_path / "t.duckdb")
    rid = run_fetch(fake, store, RunOptions("dv_1", today=TODAY))
    rows = store.con.execute(
        "SELECT scope, component_id, code FROM issues WHERE run_id = ?", [rid]
    ).fetchall()
    assert rows == [("dataset", None, code)]
    assert store.get_run(rid)["status"] == "partial"


def test_a_failed_dataset_trend_records_an_issue_for_each_dataset(tmp_path):
    fake = _with_datasets()
    fake.posts.insert(
        0,
        (lambda b: is_trend(b) and "breakdown" in json.dumps(b), ApiError(500, "down", None)),
    )
    store = Store.open(tmp_path / "t.duckdb")
    rid = run_fetch(fake, store, RunOptions("dv_1", today=TODAY))
    rows = store.con.execute(
        "SELECT scope, component_id, code FROM issues WHERE run_id = ? ORDER BY 2", [rid]
    ).fetchall()
    assert rows == [
        ("dataset", "dataset/ds_a", "http_500"),
        ("dataset", "dataset/ds_b", "http_500"),
    ]


def test_add_pair_keeps_an_ok_run_ok_beside_the_note_about_dataset_names(store):
    from chd.fetch import add_pair

    fake = _with_connection(ApiError(403, "forbidden", "forbidden"))
    rid = run_fetch(fake, store, RunOptions("dv_1", today=TODAY))
    assert store.get_run(rid)["status"] == "ok"
    assert "no_dataset_names" in store.issue_codes(rid)
    assert add_pair(fake, store, rid, "variables/l", "metrics/occurrences")[1] == 0
    assert store.get_run(rid)["status"] == "ok"


def test_add_pair_does_not_count_the_datasets_as_checked_components(tmp_path):
    # Every component fails, but the events of the datasets are stored. The run is failed,
    # and a new pair checks no component, so it stays failed.
    from chd.fetch import add_pair

    fake = _with_datasets()
    fake.posts.insert(
        0, (lambda b: is_trend(b) and "breakdown" not in json.dumps(b), ApiError(500, "down"))
    )
    fake.posts.insert(0, (is_instances, ApiError(500, "down")))
    store = Store.open(tmp_path / "t.duckdb")
    rid = run_fetch(fake, store, RunOptions("dv_1", today=TODAY))
    assert store.get_run(rid)["status"] == "failed"
    assert (
        store.con.execute(
            "SELECT count(*) FROM daily_values WHERE run_id = ? AND starts_with(component_id, 'dataset/')",
            [rid],
        ).fetchone()[0]
        > 0
    )
    fake.posts = []
    assert add_pair(fake, store, rid, "variables/page", "metrics/orders")[1] == 0
    assert store.get_run(rid)["status"] == "failed"


def test_a_refused_list_of_datasets_is_an_issue_with_adobe_s_code(tmp_path):
    refused = {
        "columns": {
            "columnIds": [],
            "columnErrors": [
                {"columnId": "0", "errorCode": "unauthorized_dimension", "errorDescription": "no"}
            ],
        },
        "rows": [],
    }
    fake = _with_datasets(ranked=refused)
    store = Store.open(tmp_path / "t.duckdb")
    rid = run_fetch(fake, store, RunOptions("dv_1", today=TODAY))
    rows = store.con.execute(
        "SELECT scope, component_id, code, message FROM issues WHERE run_id = ?", [rid]
    ).fetchall()
    assert rows == [("dataset", None, "unauthorized_dimension", "no")]
    assert store.get_run(rid)["status"] == "partial"


def test_a_refused_top_list_of_the_pair_is_an_issue_with_adobe_s_code(store):
    refused = {
        "columns": {"columnErrors": [{"columnId": "0", "errorCode": "unauthorized_metric"}]},
        "rows": [],
    }
    fake = fake_for(
        "dv_1",
        metric_rows(1),
        custom_dims(),
        posts=[(lambda b: not is_trend(b) and not is_instances(b), refused)],
    )
    rid = run_fetch(fake, store, opts())
    ind = [(r[2], r[3]) for r in issues(store, rid) if r[0] == "individual"]
    # The 2 top 100 lists, each with Adobe's code and not "no_rows".
    assert [code for code, _ in ind] == ["unauthorized_metric"] * 2
    assert all("Top 100" in message for _, message in ind)


def test_a_selection_that_leaves_out_everything_says_so_and_still_tests_anomaly(tmp_path):
    fake = _with_datasets()
    fake.posts.insert(0, (is_anomaly_trend, ApiError(403, "no", "invalid_access")))
    store = Store.open(tmp_path / "t.duckdb")
    opts_ = RunOptions("dv_1", today=TODAY, selection=Selection(include=["nothing/*"]))
    rid = run_fetch(fake, store, opts_)
    codes = store.issue_codes(rid)
    assert "nothing_selected" in codes and "no_components" not in codes
    assert "anomaly_not_allowed" in codes
    datasets = [b for b in fake.trend_bodies() if "breakdown" in json.dumps(b)]
    assert datasets and not any(is_anomaly_trend(b) for b in datasets)


def test_a_time_field_of_a_dataset_raises_alerts_and_a_standard_one_does_not(store):
    dims = [
        {
            "id": "variables/daterangeday",
            "name": "Day",
            "type": "time",
            "sourceFieldType": "standard",
        },
        {
            "id": "variables/order_time",
            "name": "Order time",
            "type": "time",
            "schemaPath": "commerce.order.time",
            "dataSetIds": ["ds_a"],
            "dataSetType": "event",
        },
    ]
    rid = run_fetch(fake_for("dv_1", metric_rows(1), dims), store, opts())
    got = dict(
        store.con.execute(
            "SELECT component_id, alerts FROM components WHERE run_id = ? AND kind = 'dimension'",
            [rid],
        ).fetchall()
    )
    assert got == {"variables/daterangeday": False, "variables/order_time": True}
