"""Fetch orchestration: one run = catalog, anomaly probe, batched trends, and the first
Individual Component Summary pair. add_pair adds another pair to a stored run.

All store writes happen on the calling thread; worker threads only call the API.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from importlib import metadata
from typing import Any, Literal

import requests

from chd.api.auth import SignInUnavailable
from chd.api.client import ApiError, unreadable
from chd.api.reports import (
    INVALID_RESPONSE,
    MALFORMED,
    Column,
    ColumnError,
    DailyValue,
    MalformedResponse,
    RefusedAnswer,
    instances_body,
    parse_instances,
    parse_items,
    parse_ranked,
    parse_trend,
    top_items_body,
    trend_body,
)
from chd.catalog import (
    DATASET_PREFIX,
    Component,
    Dataset,
    Group,
    Selection,
    build_catalog,
    catalog_groups,
    datasets_of,
    dimension_column,
    left_out_of,
)
from chd.config import ConfigError
from chd.dates import RunWindow, today_in_zone
from chd.lookup import component_rows
from chd.store import Store
from chd.text import inert

log = logging.getLogger(__name__)

NO_COMPONENTS_MESSAGE = (
    "The API returned no dimensions or metrics for this data view. "
    "The credential's product profile probably hides them."
)
NOTHING_SELECTED_MESSAGE = (
    "--include or --exclude left out every dimension and metric of this data view, so the run "
    "checked no component. The report lists the components that were left out."
)
ANOMALY_MESSAGE = (
    "This credential is not allowed to use anomaly detection. "
    "The run continued without expected values or anomaly flags."
)

INDIVIDUAL_PREFIX = "individual/"
OCCURRENCES = "metrics/occurrences"
# Adobe flags anomalies only when the credential is allowed to; these issue codes say it was not.
NO_ANOMALY_CODES = ("anomaly_not_allowed", "anomaly_probe_failed")
NETWORK_ERROR = "network_error"
SIGN_IN_UNAVAILABLE = "sign_in_unavailable"
INTERRUPTED = "interrupted"
INTERRUPTED_MESSAGE = "The run stopped before this component was read."
INTERRUPTED_PAIR_MESSAGE = "The run stopped before the Individual Component Summary was read."

# The 3 requests of one Individual Component Summary pair.
PairKind = Literal["current", "historical", "trend"]
# Plain names for the Individual requests, used in issue messages.
INDIVIDUAL_LABELS: dict[PairKind, str] = {
    "current": "Top 100 values for yesterday",
    "historical": "Top 100 values for the previous 90 days",
    "trend": "Daily trend",
}


def pair_series_id(pair: int) -> str:
    """The component_id that holds a pair's daily trend in daily_values."""
    return f"{INDIVIDUAL_PREFIX}{pair}"


def _no_rows_message(kind: PairKind, label: str) -> str:
    return (
        f"{INDIVIDUAL_LABELS[kind]} ({label}): no rows came back. The credential's product profile "
        "may hide this dimension, or it had no data."
    )


def _probe_failed_message(e: Exception) -> str:
    # Only the exception type: messages can carry URLs; never headers.
    return (
        f"Anomaly detection could not be tested because the test request failed "
        f"({type(e).__name__}). The run continued without expected values or anomaly flags."
    )


def _network_message(e: requests.RequestException) -> str:
    # Only the exception type: requests messages can carry URLs; never headers.
    return f"The request failed with a network error ({type(e).__name__})."


# Requests that run at the same time. In live timing runs on 410 components, a run took about 1
# minute with 8 workers, 2 minutes with 4 and 3 minutes with 2. Adobe sent no rate limit errors.
# The client's Pacer keeps any number of workers within Adobe's limit of 12 requests in 6 s.
DEFAULT_WORKERS = 8


@dataclass
class RunOptions:
    data_view_id: str
    segment_id: str | None = None
    today: date | None = None
    dimension: str = "variables/page"
    metric: str = "metrics/occurrences"
    dimension_name: str | None = "Page"
    metric_name: str | None = "Occurrences"
    metric_type: str | None = "int"
    batch_size: int = 20
    workers: int = DEFAULT_WORKERS
    # Optional narrowing of the catalog, and the tags whose alerts are turned back on.
    selection: Selection | None = None
    # How many days late the data lands. The run date moves back by this many days.
    lag_days: int = 0


# The tool's name on PyPI. The Python package is "chd", but "chd" on PyPI is another project.
DIST_NAME = "cja-health-duckdb"


def _tool_version() -> str:
    try:
        return metadata.version(DIST_NAME)
    except metadata.PackageNotFoundError:
        return "unknown"


# The standard dimension whose items are the IDs of the datasets. The daily events of each
# dataset are Occurrences with a breakdown filter on one item. A live check on 2026-12-15
# showed that the sums of the datasets equal the total of Occurrences, also with a credential
# that may not use segments.
DATASET_DIMENSION = "variables/platformdatasetid"
# The most datasets a run counts. A connection rarely has more.
DATASET_LIMIT = 200


# The fields of the data view that a run reads. parentDataGroupId names its connection.
DATA_VIEW_EXPANSION = "name,timezoneDesignator,parentDataGroupId"
NO_DATASET_NAMES = "no_dataset_names"
NO_DATASET_NAMES_MESSAGE = (
    "The connection of the data view could not be read, so the groups name each dataset by its "
    "ID. The credential may not be allowed to read connections. The components are still "
    "checked."
)


@dataclass
class RunCatalog:
    """What a run checks: the components, their groups, and the data view and its datasets."""

    components: list[Component]
    groups: list[Group]
    data_view: dict
    datasets: dict[str, Dataset]
    # Whether the connection of the data view, which names its datasets, could be read.
    datasets_read: bool = True
    # The number of GET requests it took, for a dry run.
    requests: int = 0
    # Whether the data view has the standard dataset ID dimension, which counts the events of
    # each dataset.
    dataset_dimension: bool = False
    # The ID, name and kind of each component that --include or --exclude left out.
    left_out: list[tuple[str, str, str]] = field(default_factory=list)


def read_catalog(client: Any, data_view_id: str, selection: Selection | None = None) -> RunCatalog:
    """Read the data view, its connection and every component, and build the catalog."""
    data_view = client.get(f"/data/dataviews/{data_view_id}", {"expansion": DATA_VIEW_EXPANSION})
    # An answer of another form, e.g., a list where an object belongs, is not read at all. A
    # single entry of a list that cannot be read is left out by build_catalog.
    if not isinstance(data_view, dict):
        raise unreadable("the data view")
    requests_made = 1
    datasets: dict[str, Dataset] = {}
    read = True
    connection = data_view.get("parentDataGroupId")
    if isinstance(connection, str) and connection:
        requests_made += 1
        try:
            datasets = datasets_of(
                client.get(f"/data/connections/{connection}", {"expansion": "name,dataSets"})
            )
        except ApiError:
            # Only the names and the types of the datasets come from here. A credential that
            # may not read connections still checks every component.
            read = False
    metrics = component_rows(client, data_view_id, "metric")
    dimensions = component_rows(client, data_view_id, "dimension")
    # component_rows reads one page of up to 1,000 rows at a time.
    requests_made += max(1, -(-len(metrics) // 1000)) + max(1, -(-len(dimensions) // 1000))
    components = build_catalog(metrics, dimensions, datasets, selection)
    return RunCatalog(
        components,
        catalog_groups(components, datasets),
        data_view,
        datasets,
        read,
        requests_made,
        any(isinstance(r, dict) and r.get("id") == DATASET_DIMENSION for r in dimensions),
        left_out_of(metrics, dimensions, selection),
    )


def fetch_catalog(
    client: Any, data_view_id: str, selection: Selection | None = None
) -> tuple[list[Component], dict]:
    """Return the run catalog and the data view dict (name, timezoneDesignator)."""
    found = read_catalog(client, data_view_id, selection)
    return found.components, found.data_view


def data_view_zone(data_view: dict) -> str:
    """The data view's time zone name, or "UTC" when Adobe sent none."""
    zone = data_view.get("timezoneDesignator")
    if zone is None or zone == "":
        return "UTC"
    if not isinstance(zone, str):
        # A guess here would move the run to another day.
        raise unreadable("the data view's time zone")
    return zone


def data_view_name(data_view: dict, data_view_id: str) -> str:
    name = data_view.get("name")
    return name if isinstance(name, str) and name else data_view_id


def probe_anomaly(
    client: Any,
    data_view_id: str,
    window: RunWindow,
    column: Column,
    segment_id: str | None = None,
) -> bool:
    """One trend request with anomaly detection. False only on invalid_access.

    Any other ApiError or network error is raised; callers decide how to report it.
    """
    allowed, _answer = _probe(client, data_view_id, window, column, segment_id)
    return allowed


def probe_dimension_count(
    client: Any, data_view_id: str, window: RunWindow, column: Column
) -> bool:
    """One report of a dimension, as a run counts it. False when Adobe refuses it.

    Any ApiError or network error is raised; callers decide how to report it.
    """
    days = window.trend_days()
    body = instances_body(data_view_id, days, column, None)
    _values, errors = parse_instances(client.post_report(body), column, days)
    return not errors


def _probe(
    client: Any, data_view_id: str, window: RunWindow, column: Column, segment_id: str | None
) -> tuple[bool, Any]:
    """probe_anomaly, with Adobe's answer when anomaly detection is allowed.

    The request is the one that a trend batch of this column alone would send, so a run
    stores the answer and does not ask for the column again.
    """
    body = trend_body(data_view_id, window.trend_range(), [column], segment_id, True)
    try:
        answer = client.post_report(body)
    except ApiError as e:
        if e.error_code == "invalid_access":
            return False, None
        raise
    return True, answer


# The most derived fields that CJA accepts in one report request. A live check on 2026-12-16
# showed that a request with 7 answered every column with invalid_data: "Maximum of 5 metrics
# and dimensions from derived fields are allowed in a reporting request."
DERIVED_PER_REQUEST = 5


def _batches(
    columns: list[Column], size: int, derived: frozenset[str] = frozenset()
) -> list[list[Column]]:
    """The columns in batches of at most size, each with at most DERIVED_PER_REQUEST of the
    columns whose IDs are in derived. The order of the columns stays."""
    size = max(1, size)
    out: list[list[Column]] = []
    held = 0
    for col in columns:
        is_derived = col.component_id in derived
        if not out or len(out[-1]) >= size or (is_derived and held >= DERIVED_PER_REQUEST):
            out.append([])
            held = 0
        out[-1].append(col)
        held += is_derived
    return out


def trend_batches(components: list[Component], size: int) -> int:
    """How many daily trend requests a run makes for the metrics of the catalog, after the
    anomaly probe's first column."""
    metrics = [c.column for c in components if not c.column.exists_dimension]
    derived = frozenset(c.id for c in components if c.source == "derived")
    return 1 + len(_batches(metrics[1:], size, derived)) if metrics else 0


@contextmanager
def _pool(workers: int, client: Any = None) -> Iterator[ThreadPoolExecutor]:
    """A worker pool that drops its waiting requests when the caller stops, e.g. on Ctrl-C.

    A plain `with ThreadPoolExecutor()` waits for every queued request before it lets an
    exception through, so Ctrl-C would still send the whole run. Requests that already
    started finish, because a thread cannot be stopped from outside.

    On Ctrl-C the client is also told to stop. Without that, a worker that was waiting to try
    a request again would keep trying, and the command would not end until it gave up.
    """
    pool = ThreadPoolExecutor(max_workers=max(1, workers))
    try:
        yield pool
    except BaseException as e:
        pool.shutdown(wait=False, cancel_futures=True)
        stop = getattr(client, "stop", None)
        # An ordinary error keeps the client usable, e.g., for the next data view of the run.
        if stop is not None and not isinstance(e, Exception):
            stop()
        raise
    pool.shutdown(wait=True)


def _quiet(message: str) -> None:
    """The default progress callback: say nothing."""


def run_fetch(
    client: Any,
    store: Store,
    opts: RunOptions,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    progress: Callable[[str], None] = _quiet,
) -> int:
    """progress gets a short plain message after each step, e.g. for a status line."""
    progress("Reading the data view and its components.")
    found = read_catalog(client, opts.data_view_id, opts.selection)
    catalog, data_view = found.components, found.data_view
    progress(f"Found {len(catalog)} components to check.")
    zone = data_view_zone(data_view)
    try:
        data_view_today = today_in_zone(zone, now())
    except ConfigError:
        # This computer does not know the time zone. A date that was given needs no time
        # zone, so the run goes on without the check that the date is not after today.
        if opts.today is None:
            raise
        data_view_today = opts.today
    if opts.today is not None and opts.today > data_view_today:
        # The last full day would be today or later, which has no full data yet.
        raise ConfigError(
            f"The date {opts.today.isoformat()} is after today in the data view's time zone "
            f"({zone}), which is {data_view_today.isoformat()}. Give a date up to "
            f"{data_view_today.isoformat()}."
        )
    # With --lag-days, the run date moves back, so that the last day of the run is a day whose
    # data has landed, e.g., the day before yesterday for data that lands a day late.
    today = (opts.today or data_view_today) - timedelta(days=opts.lag_days)
    window = RunWindow.for_today(today)
    run_id = store.create_run(
        opts.data_view_id,
        data_view_name(data_view, opts.data_view_id),
        opts.segment_id,
        today,
        zone,
        _tool_version(),
        date_given=opts.today is not None,
        lag_days=opts.lag_days,
    )
    try:
        store.add_groups(run_id, found.groups)
        store.add_datasets(run_id, sorted(found.datasets.values(), key=lambda d: d.id))
        store.add_left_out(run_id, found.left_out)
        if not found.datasets_read:
            # The names are only for the page. The run checks every component, so this note
            # does not make the run partial.
            store.add_issue(run_id, "permissions", None, NO_DATASET_NAMES, NO_DATASET_NAMES_MESSAGE)
        status = _run(
            client,
            store,
            opts,
            run_id,
            catalog,
            window,
            progress,
            found.dataset_dimension,
            bool(found.left_out),
        )
    except BaseException:
        try:
            _note_interrupted(store, run_id)
        finally:
            store.finish_run(run_id, "failed")
        raise
    store.finish_run(run_id, status)
    return run_id


def _note_interrupted(store: Store, run_id: int) -> None:
    """Say what a run that stopped part way, e.g., on Ctrl-C, did not read.

    Each component without a daily value or an issue gets an issue. The pair gets one too,
    because the pair is read last. add_pair keeps a failed run failed while such an issue is
    there, so a pair added later cannot make the run look whole.
    """
    store.add_unread_issues(run_id, INTERRUPTED, INTERRUPTED_MESSAGE)
    for p in store.list_pairs(run_id):
        store.add_issue(
            run_id, "individual", pair_series_id(p["pair"]), INTERRUPTED, INTERRUPTED_PAIR_MESSAGE
        )


def _run(
    client: Any,
    store: Store,
    opts: RunOptions,
    run_id: int,
    catalog: list[Component],
    window: RunWindow,
    progress: Callable[[str], None] = _quiet,
    dataset_dimension: bool = False,
    left_out: bool = False,
) -> Literal["ok", "partial", "failed"]:
    issue_count = 0
    value_count = 0

    def issue(scope: str, component_id: str | None, code: str, message: str) -> None:
        nonlocal issue_count
        issue_count += 1
        store.add_issue(run_id, scope, component_id, code, message)

    store.add_components(run_id, catalog)
    if not catalog:
        if left_out:
            issue("selection", None, "nothing_selected", NOTHING_SELECTED_MESSAGE)
        else:
            issue("permissions", None, "no_components", NO_COMPONENTS_MESSAGE)

    # A metric is in the daily trends. A dimension is counted by its instances, with one report
    # of the dimension each.
    columns = [c.column for c in catalog if not c.column.exists_dimension]
    derived = frozenset(c.id for c in catalog if c.source == "derived")
    counted = [c.column for c in catalog if c.column.exists_dimension]
    anomaly = True
    rest = columns
    # The trends of the datasets need the test too, also when the run checks no component.
    if catalog or dataset_dimension:
        # Without a metric, e.g., with --include "variables/*", the probe asks for Occurrences,
        # because the trends of the datasets still need to know whether anomaly detection is
        # allowed. Its values are then not stored.
        probe = columns[0] if columns else Column(OCCURRENCES, OCCURRENCES)
        try:
            allowed, answer = _probe(client, opts.data_view_id, window, probe, opts.segment_id)
        except (ApiError, SignInUnavailable, requests.RequestException) as e:
            anomaly = False
            issue("permissions", None, "anomaly_probe_failed", _probe_failed_message(e))
        else:
            if allowed and columns:
                # The probe asked for the trend of the first column, as a batch of that column
                # alone would. Store its answer and leave the column out of the batches.
                value_count += _store_batch(store, run_id, columns[:1], lambda: answer, issue)
                rest = columns[1:]
            elif not allowed:
                anomaly = False
                issue("permissions", None, "anomaly_not_allowed", ANOMALY_MESSAGE)

    progress("Anomaly detection is allowed." if anomaly else "Anomaly detection is not available.")
    data_view_id, seg = opts.data_view_id, opts.segment_id
    pair = store.add_pair(
        run_id,
        opts.dimension,
        opts.metric,
        opts.dimension_name,
        opts.metric_name,
        opts.metric_type,
    )

    datasets = _dataset_columns(client, opts, window, issue) if dataset_dimension else []
    days = window.trend_days()
    in_catalog = next((c.column for c in catalog if c.id == opts.dimension), None)
    pair_dimension = in_catalog or pair_dimension_column(client, data_view_id, opts.dimension)
    with _pool(opts.workers, client) as pool:
        dataset_futures: list[tuple[list[Column], Future]] = [
            (
                batch,
                pool.submit(
                    client.post_report,
                    trend_body(data_view_id, window.trend_range(), batch, seg, anomaly),
                ),
            )
            for batch in _batches(datasets, opts.batch_size)
        ]
        batch_futures: list[tuple[list[Column], Future]] = [
            (
                batch,
                pool.submit(
                    client.post_report,
                    trend_body(data_view_id, window.trend_range(), batch, seg, anomaly),
                ),
            )
            for batch in _batches(rest, opts.batch_size, derived)
        ]
        count_futures: list[tuple[Column, Future]] = [
            (col, pool.submit(client.post_report, instances_body(data_view_id, days, col, seg)))
            for col in counted
        ]
        trend_col, ind_futures = _submit_pair(
            pool, client, data_view_id, seg, window, anomaly, pair_dimension, opts.metric, pair
        )

        # Results are written here, on the calling thread, in submission order.
        total = len(batch_futures)
        for done, (batch, fut) in enumerate(batch_futures, start=1):
            wait([fut])
            progress(f"Daily trends: {done} of {total} requests done.")
            value_count += _store_batch(store, run_id, batch, fut.result, issue)

        for done, (col, fut) in enumerate(count_futures, start=1):
            wait([fut])
            progress(f"Dimension counts: {done} of {len(count_futures)} requests done.")
            value_count += _store_batch(
                store,
                run_id,
                [col],
                fut.result,
                issue,
                parse=_instances_of(col, days),
            )

        # The events of each dataset check no component, so they do not count in value_count.
        for batch, fut in dataset_futures:
            wait([fut])
            _store_batch(store, run_id, batch, fut.result, issue, scope="dataset")

        label = _pair_label(opts.dimension_name or opts.dimension, opts.metric_name or opts.metric)
        _store_pair(store, run_id, pair, trend_col, days, ind_futures, label, issue, progress)

    # The pair checks no component, so a run whose only values are the pair's trend is failed.
    if value_count == 0:
        return "failed"
    return "partial" if issue_count else "ok"


def _instances_of(
    column: Column, days: list[date]
) -> Callable[[Any], tuple[list[DailyValue], list[ColumnError]]]:
    """The parser of an answer to instances_body for the column."""

    def parse(resp: Any) -> tuple[list[DailyValue], list[ColumnError]]:
        return parse_instances(resp, column, days)

    return parse


def pair_dimension_column(client: Any, data_view_id: str, dimension: str) -> Column:
    """The column that counts the dimension of a pair, from the data view's list of dimensions.

    The list says how the data view names the item without a value. When the list cannot be
    read, the column uses the name "No value", which most data views keep.
    """
    try:
        rows = component_rows(client, data_view_id, "dimension")
    except (ApiError, SignInUnavailable, requests.RequestException):
        rows = []
    row = next((r for r in rows if isinstance(r, dict) and r.get("id") == dimension), None)
    return dimension_column(dimension, row)


def _store_batch(
    store: Store,
    run_id: int,
    batch: list[Column],
    answer: Callable[[], Any],
    issue: Callable[[str, str | None, str, str], None],
    scope: str = "column",
    parse: Callable[[Any], tuple[list[DailyValue], list[ColumnError]]] | None = None,
) -> int:
    """Write one trend batch on the calling thread, and return the number of daily values.

    answer gives Adobe's answer or raises the error of the request, e.g., Future.result.
    scope is the scope of its issues: "column" for components and "dataset" for datasets.
    parse reads the answer. The default reads a daily trend of the batch.
    """
    try:
        values, errors = (parse or (lambda r: parse_trend(r, batch)))(answer())
    except ApiError as e:
        code = e.error_code or f"http_{e.status}"
        for col in batch:
            issue(scope, col.component_id, code, e.message)
        return 0
    except MalformedResponse:
        for col in batch:
            issue(scope, col.component_id, INVALID_RESPONSE, MALFORMED)
        return 0
    except SignInUnavailable as e:
        # Signing in again failed for a while. Later requests may still work.
        for col in batch:
            issue(scope, col.component_id, SIGN_IN_UNAVAILABLE, str(e))
        return 0
    except requests.RequestException as e:
        for col in batch:
            issue(scope, col.component_id, NETWORK_ERROR, _network_message(e))
        return 0
    store.add_daily_values(run_id, values)
    for err in errors:
        issue(scope, err.component_id, err.error_code, err.message)
    return len(values)


def _dataset_columns(
    client: Any,
    opts: RunOptions,
    window: RunWindow,
    issue: Callable[[str, str | None, str, str], None],
) -> list[Column]:
    """One column for each dataset with events in the run's days, from one ranked request.

    A failed request records an issue, and the run goes on without the datasets.
    """
    body = top_items_body(
        opts.data_view_id,
        window.trend_range(),
        DATASET_DIMENSION,
        "metrics/occurrences",
        opts.segment_id,
        DATASET_LIMIT,
    )
    try:
        items = parse_items(client.post_report(body))
    except ApiError as e:
        issue("dataset", None, e.error_code or f"http_{e.status}", e.message)
        return []
    except RefusedAnswer as e:
        issue("dataset", None, e.code, e.message)
        return []
    except MalformedResponse:
        issue("dataset", None, INVALID_RESPONSE, MALFORMED)
        return []
    except SignInUnavailable as e:
        issue("dataset", None, SIGN_IN_UNAVAILABLE, str(e))
        return []
    except requests.RequestException as e:
        issue("dataset", None, NETWORK_ERROR, _network_message(e))
        return []
    return [
        Column(DATASET_PREFIX + value, "metrics/occurrences", item=(DATASET_DIMENSION, item_id))
        for item_id, value, count in items
        if count > 0
    ]


def _pair_label(dimension: str, metric: str) -> str:
    return f"{dimension} by {metric}"


def _submit_pair(
    pool: ThreadPoolExecutor,
    client: Any,
    data_view_id: str,
    seg: str | None,
    window: RunWindow,
    anomaly: bool,
    dimension: Column,
    metric: str,
    pair: int,
) -> tuple[Column, dict[PairKind, Future]]:
    """Start the 3 requests of one pair: top 100 twice and the daily trend.

    dimension is the column that counts the dimension. With Occurrences, the daily trend counts
    the events where the dimension has a value, as the dimension's own count does. Any other
    metric may count a session or a person once over events with and without a value, so the
    total less the item without a value would be wrong. Its daily trend is the metric alone.
    """
    sid = pair_series_id(pair)
    dim = dimension.component_id
    trend: dict
    if metric == OCCURRENCES:
        trend_col = replace(dimension, component_id=sid)
        trend = instances_body(data_view_id, window.trend_days(), trend_col, seg)
    else:
        trend_col = Column(sid, metric)
        trend = trend_body(data_view_id, window.trend_range(), [trend_col], seg, anomaly)
    bodies: dict[PairKind, dict] = {
        "current": top_items_body(data_view_id, window.yesterday_range(), dim, metric, seg),
        "historical": top_items_body(data_view_id, window.historical_range(), dim, metric, seg),
        "trend": trend,
    }
    return trend_col, {k: pool.submit(client.post_report, b) for k, b in bodies.items()}


def _store_pair(
    store: Store,
    run_id: int,
    pair: int,
    trend_col: Column,
    days: list[date],
    futures: dict[PairKind, Future],
    label: str,
    issue: Callable[[str, str | None, str, str], None],
    progress: Callable[[str], None],
) -> tuple[int, int]:
    """Write one pair's results on the calling thread.

    Returns the number of daily values, and how many of the 3 requests stored any rows.
    """
    cid = trend_col.component_id
    value_count = 0
    stored = 0
    for done, (kind, fut) in enumerate(futures.items(), start=1):
        wait([fut])
        progress(f"Individual Component Summary: {done} of {len(futures)} requests done.")
        what = f"{INDIVIDUAL_LABELS[kind]} ({label})"
        try:
            resp = fut.result()
        except ApiError as e:
            issue("individual", cid, e.error_code or f"http_{e.status}", f"{what}: {e.message}")
            continue
        except SignInUnavailable as e:
            issue("individual", cid, SIGN_IN_UNAVAILABLE, f"{what}: {e}")
            continue
        except requests.RequestException as e:
            issue("individual", cid, NETWORK_ERROR, f"{what}: {_network_message(e)}")
            continue
        try:
            if kind in ("current", "historical"):
                ranked, _total = parse_ranked(resp)
            else:
                values, errors = (
                    parse_instances(resp, trend_col, days)
                    if trend_col.exists_dimension
                    else parse_trend(resp, [trend_col])
                )
        except RefusedAnswer as e:
            issue("individual", cid, e.code, f"{what}: {e.message}")
            continue
        except MalformedResponse:
            issue("individual", cid, INVALID_RESPONSE, f"{what}: {MALFORMED}")
            continue
        if kind == "current" or kind == "historical":
            store.add_top_items(run_id, kind, ranked, pair=pair)
            empty = not ranked
            got_rows = bool(ranked)
        else:
            store.add_daily_values(run_id, values)
            value_count += len(values)
            for err in errors:
                issue("individual", cid, err.error_code, f"{what}: {err.message}")
            empty = not values and not errors
            got_rows = bool(values)
        if empty:
            # Spec section 7: zero rows may be a permission gap, not "no data".
            issue("individual", cid, "no_rows", _no_rows_message(kind, label))
        stored += got_rows
    return value_count, stored


def add_pair(
    client: Any,
    store: Store,
    run_id: int,
    dimension: str,
    metric: str,
    dimension_name: str | None = None,
    metric_name: str | None = None,
    metric_type: str | None = None,
    progress: Callable[[str], None] = _quiet,
) -> tuple[int, int]:
    """Fetch one more pair for a stored run, for the same data view, segment and dates.

    Returns the pair number and how many problems it had. The status of the run then follows
    the issues it holds, as _status_after_pair says: e.g., a run that was "ok" becomes
    "partial" when the new pair had problems. A run that was "failed" becomes "partial" when
    the new pair stored some data, unless the run holds no component value or stopped part
    way.
    """
    run = store.get_run(run_id)
    if run["status"] == "running":
        raise ConfigError(f'Run {run_id} is still marked "running". Choose a finished run.')
    # A pair with the same dimension and metric that stored nothing, e.g., the first pair of a
    # failed run, is tried again. It is removed once the new pair is stored.
    empty: int | None = None
    for p in store.list_pairs(run_id):
        if p["dimension"] == dimension and p["metric"] == metric:
            if not store.pair_has_data(run_id, p["pair"], pair_series_id(p["pair"])):
                empty = p["pair"]
                continue
            # The names come from Adobe, so each passes through inert().
            held = _pair_label(
                inert(p["dimension_name"] or dimension), inert(p["metric_name"] or metric)
            )
            raise ConfigError(f"Run {run_id} already holds {held}.")
    codes = {
        r[0]
        for r in store.con.execute("SELECT code FROM issues WHERE run_id = ?", [run_id]).fetchall()
    }
    anomaly = not codes.intersection(NO_ANOMALY_CODES)
    window = RunWindow.for_today(run["today"])
    column = pair_dimension_column(client, run["data_view_id"], dimension)
    pair = store.add_pair(run_id, dimension, metric, dimension_name, metric_name, metric_type)
    problems = 0

    def issue(scope: str, component_id: str | None, code: str, message: str) -> None:
        nonlocal problems
        problems += 1
        store.add_issue(run_id, scope, component_id, code, message)

    label = _pair_label(dimension_name or dimension, metric_name or metric)
    try:
        with _pool(3, client) as pool:
            trend_col, futures = _submit_pair(
                pool,
                client,
                run["data_view_id"],
                run["segment_id"],
                window,
                anomaly,
                column,
                metric,
                pair,
            )
            _values, stored = _store_pair(
                store, run_id, pair, trend_col, window.trend_days(), futures, label, issue, progress
            )
    except BaseException:
        # A pair that stopped part way, e.g. on Ctrl-C or a failed sign-in, would block a retry
        # of the same dimension and metric. Remove it, so the run looks as it did before.
        store.delete_pair(run_id, pair, pair_series_id(pair))
        raise
    if empty is not None:
        store.delete_pair(run_id, empty, pair_series_id(empty))
    status = _status_after_pair(
        run["status"], stored, store.issue_codes(run_id), _has_component_values(store, run_id)
    )
    if status != run["status"]:
        store.set_status(run_id, status)
    return pair, problems


def _has_component_values(store: Store, run_id: int) -> bool:
    """Whether the run holds a daily value of a component, not only of a pair or a dataset."""
    row = store.con.execute(
        "SELECT count(*) FROM daily_values WHERE run_id = ?"
        " AND NOT starts_with(component_id, ?) AND NOT starts_with(component_id, ?)",
        [run_id, INDIVIDUAL_PREFIX, DATASET_PREFIX],
    ).fetchone()
    return bool(row and row[0])


def _status_after_pair(old: str, stored: int, codes: set[str], checked: bool) -> str:
    """The status of a run after add_pair, from the issues the run holds now.

    checked says whether the run holds a daily value of any component. A failed run stays
    failed when it holds none, because a pair checks no component. It also stays failed when
    the new pair stored nothing, or when the run stopped part way and its issues still say so.
    Else the run is "partial" while it holds an issue other than the note that the dataset names
    could not be read, and "ok" when it holds none, e.g., after
    the pair replaced an empty pair that held the only issues.
    """
    if old == "failed" and (not checked or not stored or INTERRUPTED in codes):
        return "failed"
    # The note that the dataset names could not be read does not make a run partial, as in
    # run_fetch.
    return "partial" if codes - {NO_DATASET_NAMES} else "ok"
