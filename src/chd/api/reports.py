"""Pure builders and parsers for Customer Journey Analytics 2.0 POST /reports. No I/O."""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

MALFORMED = "Adobe sent an answer in a form that the tool could not read."
# The issue code of an answer that the tool could not read. fetch.py and client.py use it too.
INVALID_RESPONSE = "invalid_response"


class MalformedResponse(Exception):
    """A report answer was valid JSON but did not have the parts a report has."""


class RefusedAnswer(Exception):
    """Adobe answered a request of one column with an error for that column, e.g.,
    unauthorized_dimension. code and message are Adobe's."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _refused(resp: Any) -> None:
    """Raise RefusedAnswer when the answer names an error for its column."""
    errors = ((resp.get("columns") if isinstance(resp, dict) else None) or {}).get(
        "columnErrors"
    ) or []
    if errors:
        e = errors[0]
        raise RefusedAnswer(
            _text(e.get("errorCode") or INVALID_RESPONSE), _text(e.get("errorDescription") or "")
        )


@contextmanager
def _checked() -> Iterator[None]:
    """Raise MalformedResponse for an answer of the wrong shape.

    Without it, e.g., a list in place of an object or a missing value would end the whole run
    with an error trace. The caller records the problem for that one request and goes on.
    ArithmeticError covers a number too large for a float, e.g., one with 400 digits.
    """
    try:
        yield
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, ArithmeticError):
        raise MalformedResponse(MALFORMED) from None


def _count_or_none(value: Any) -> float | None:
    """The value as a finite number, or None when it is not one, e.g., null, NaN or text."""
    if isinstance(value, bool):
        return None
    try:
        return _count(value)
    except (TypeError, ValueError, ArithmeticError):
        return None


def _count(value: Any) -> float:
    """The value as a finite number. NaN and infinity, which JSON can hold, are not a count."""
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("not a finite number")
    return number


# The item that a dimension report gives the events without a value of the dimension. Its label
# is "No value" unless the data view renames it. A text dimension gives it the item ID
# "No value". A dimension of numbers or times gives it one of the NUMBER_NONE_IDS. A live check
# on 2026-12-16 found 9223372036854775808 for decimal and whole numbers, and 0 for a time.
NO_VALUE = "No value"
NUMBER_NONE_IDS = ("9223372036854775808", "0")


@dataclass(frozen=True)
class Column:
    component_id: str
    metric_id: str
    # A dimension. The column then counts the metric on the events where the dimension has a
    # value: its instances. A report of the dimension gives them, with no segment. See
    # instances_body.
    exists_dimension: str | None = None
    # A dimension and one of its item IDs. The metric then counts only that item, e.g., the
    # events of one dataset. CJA allows this breakdown filter also for a credential that may not
    # use segments.
    item: tuple[str, str] | None = None
    # How a report of exists_dimension names the item of the events without a value: its
    # label, and the item IDs that it may have.
    none_label: str = NO_VALUE
    none_ids: tuple[str, ...] = (NO_VALUE,)


@dataclass
class DailyValue:
    component_id: str
    day: date
    value: float
    expected: float | None
    upper: float | None
    lower: float | None
    anomaly: bool | None


@dataclass
class ColumnError:
    component_id: str
    error_code: str
    message: str


def _global_filters(date_range: str, segment_id: str | None) -> list[dict]:
    segments: list[dict] = [{"type": "dateRange", "dateRange": date_range}]
    if segment_id:
        segments.append({"type": "segment", "segmentId": segment_id})
    return segments


# The top 100 lists "No value" as an item of its own, whatever the data view's own setting for
# it. A rise in "No value" is often the first sign that a field stopped arriving.
NONES_BEHAVIOR = "return-nones"


def trend_body(
    data_view_id: str,
    date_range: str,
    columns: list[Column],
    segment_id: str | None,
    anomaly: bool,
) -> dict:
    metrics: list[dict] = []
    metric_filters: list[dict] = []
    for i, col in enumerate(columns):
        if col.exists_dimension:
            raise ValueError("A column that counts a dimension needs instances_body.")
        metric: dict = {"columnId": str(i), "id": col.metric_id}
        if col.item:
            fid = f"f{i}"
            metric["filters"] = [fid]
            dimension, item_id = col.item
            metric_filters.append(
                {"id": fid, "type": "breakdown", "dimension": dimension, "itemId": item_id}
            )
        metrics.append(metric)
    container: dict = {"metrics": metrics}
    if metric_filters:
        container["metricFilters"] = metric_filters
    return {
        "dataId": data_view_id,
        "globalFilters": _global_filters(date_range, segment_id),
        "metricContainer": container,
        "dimension": "variables/daterangeday",
        "settings": {"limit": 400, "dimensionSort": "asc", "includeAnomalyDetection": anomaly},
    }


def _day_range(day: date) -> str:
    return f"{day.isoformat()}T00:00:00.000/{(day + timedelta(days=1)).isoformat()}T00:00:00.000"


def instances_body(
    data_view_id: str, days: list[date], column: Column, segment_id: str | None
) -> dict:
    """A report of the column's dimension, with one column of its metric for each day.

    The total of a day's column counts the metric on every event of that day. The item without
    a value counts it on the events where the dimension has no value. The difference is the
    instances of the dimension, as Adobe Analytics counts an eVar. It needs no segment, so a
    credential that may not use segments can count it. The search asks only for the item
    without a value, so it is in the answer however many items the dimension has.
    """
    if not column.exists_dimension or not days:
        raise ValueError("instances_body needs a column that counts a dimension, and days.")
    metrics = [
        {"columnId": str(i), "id": column.metric_id, "filters": [f"d{i}"]} for i in range(len(days))
    ]
    filters = [
        {"id": f"d{i}", "type": "dateRange", "dateRange": _day_range(day)}
        for i, day in enumerate(days)
    ]
    whole = f"{days[0].isoformat()}T00:00:00.000/{(days[-1] + timedelta(days=1)).isoformat()}T00:00:00.000"
    return {
        "dataId": data_view_id,
        "globalFilters": _global_filters(whole, segment_id),
        "metricContainer": {"metrics": metrics, "metricFilters": filters},
        "dimension": column.exists_dimension,
        "search": {"itemIds": list(column.none_ids)},
        "settings": {"limit": 50, "page": 0, "nonesBehavior": NONES_BEHAVIOR},
    }


def top_items_body(
    data_view_id: str,
    date_range: str,
    dimension: str,
    metric: str,
    segment_id: str | None,
    limit: int = 100,
) -> dict:
    return {
        "dataId": data_view_id,
        "globalFilters": _global_filters(date_range, segment_id),
        "metricContainer": {"metrics": [{"columnId": "0", "id": metric, "sort": "desc"}]},
        "dimension": dimension,
        "settings": {
            "countRepeatInstances": True,
            "limit": limit,
            "page": 0,
            "nonesBehavior": NONES_BEHAVIOR,
        },
    }


def breakdown_body(
    data_view_id: str,
    date_range: str,
    dimension: str,
    metric: str,
    breakdown_dimension: str,
    item_ids: list[str],
    segment_id: str | None,
    limit: int = 10,
) -> dict:
    metrics: list[dict] = []
    segments: list[dict] = []
    for i, item_id in enumerate(item_ids):
        fid = f"f{i}"
        m: dict = {"columnId": str(i), "id": metric, "filters": [fid]}
        if i == 0:
            m["sort"] = "desc"
        metrics.append(m)
        segments.append(
            {"id": fid, "type": "breakdown", "dimension": breakdown_dimension, "itemId": item_id}
        )
    return {
        "dataId": data_view_id,
        "globalFilters": _global_filters(date_range, segment_id),
        "metricContainer": {"metrics": metrics, "metricFilters": segments},
        "dimension": dimension,
        "settings": {"countRepeatInstances": True, "limit": limit, "page": 0},
    }


def _parse_day(row: dict) -> date:
    try:
        return datetime.strptime(row["value"], "%b %d, %Y").date()
    except (KeyError, TypeError, ValueError):
        # The itemId is the years since 1900, the month counted from 0, and the day, e.g.,
        # 1260708 for August 8, 2026.
        s = str(row["itemId"])
        return date(1900 + int(s[:3]), int(s[3:5]) + 1, int(s[5:7]))


def _at(arr: list | None, i: int):
    if arr is None or i >= len(arr):
        return None
    return arr[i]


def _number_at(arr: list | None, i: int) -> float | None:
    """The number at this place, or None when there is none or it is not finite, e.g., NaN.
    A value that is not a number, e.g., an object, raises, so that it does not reach the
    database and end the run there."""
    value = _at(arr, i)
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _text(value: object) -> str:
    """The value as text. Only text and plain numbers are read, e.g., a page name of 404."""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    raise TypeError("not text")


def _places(col_meta: dict, n: int, failed: set[int]) -> dict[int, int]:
    """Where the value of each column is in the data list of a row.

    CJA leaves a column that it refused out of the data lists, and columnIds names the columns
    that are there, in order. A live check on 2026-12-15 showed this: with the columns 0 to 4
    and 1 to 3 refused, columnIds was ["0", "4"] and each data list held 2 values. Without
    columnIds, the value of column i is at place i, as in Adobe Analytics.
    """
    ids = col_meta.get("columnIds")
    if not isinstance(ids, list):
        if failed:
            # A refused column is not in the data lists, so the place of each later column is
            # not known. Reading by place would give a column the value of its neighbour.
            raise ValueError("a refused column without columnIds")
        return {i: i for i in range(n) if i not in failed}
    place: dict[int, int] = {}
    for j, cid in enumerate(ids):
        try:
            i = int(cid)
        except (TypeError, ValueError):
            continue
        if 0 <= i < n and i not in failed and i not in place:
            place[i] = j
    return place


def _trend(resp: dict, columns: list[Column]) -> tuple[list[DailyValue], list[ColumnError]]:
    col_meta = resp.get("columns") or {}
    errors: list[ColumnError] = []
    failed: set[int] = set()
    for e in col_meta.get("columnErrors") or []:
        try:
            idx = int(e["columnId"])
        except (KeyError, TypeError, ValueError):
            continue
        if not 0 <= idx < len(columns):
            continue
        failed.add(idx)
        errors.append(
            ColumnError(
                columns[idx].component_id,
                _text(e.get("errorCode") or ""),
                _text(e.get("errorDescription") or ""),
            )
        )
    place = _places(col_meta, len(columns), failed)
    values: list[DailyValue] = []
    # The days on which Adobe sent no value for a column, for each column.
    missing: dict[int, list[date]] = {}
    rows = resp.get("rows") or []
    if not rows:
        # A trend of 92 days has a row for each day. An answer without rows checked nothing,
        # so each column that Adobe did not refuse gets an issue instead of no trace at all.
        errors.extend(
            ColumnError(col.component_id, INVALID_RESPONSE, "Adobe sent no daily values.")
            for i, col in enumerate(columns)
            if i not in failed
        )
    for row in rows:
        day = _parse_day(row)
        data = row.get("data") or []
        for i, col in enumerate(columns):
            if i in failed:
                continue
            j = place.get(i)
            number = _count_or_none(data[j]) if j is not None and j < len(data) else None
            if j is None or number is None:
                # A missing value, or one that is not a number, e.g., null or NaN for a
                # calculated metric on a day without visits. Only that day of that column is
                # lost, not the other columns of the answer.
                missing.setdefault(i, []).append(day)
                continue
            anomaly = _at(row.get("dataAnomalyDetected"), j)
            values.append(
                DailyValue(
                    col.component_id,
                    day,
                    number,
                    _number_at(row.get("dataExpected"), j),
                    _number_at(row.get("dataUpperBound"), j),
                    _number_at(row.get("dataLowerBound"), j),
                    None if anomaly is None else bool(anomaly),
                )
            )
    for i in sorted(missing):
        days = missing[i]
        count = "1 day" if len(days) == 1 else f"{len(days)} days"
        errors.append(
            ColumnError(
                columns[i].component_id,
                INVALID_RESPONSE,
                f"Adobe sent no value for {count} of this component, the first on "
                f"{min(days).isoformat()}.",
            )
        )
    return values, errors


def _instances(
    resp: dict, column: Column, days: list[date]
) -> tuple[list[DailyValue], list[ColumnError]]:
    refused = (resp.get("columns") or {}).get("columnErrors") or []
    if refused:
        e = refused[0]
        return [], [
            ColumnError(
                column.component_id,
                _text(e.get("errorCode") or ""),
                _text(e.get("errorDescription") or ""),
            )
        ]
    n = len(days)
    place = _places(resp.get("columns") or {}, n, set())
    if len(place) != n:
        raise ValueError("one column for each day")

    def by_day(data: Any) -> list[float]:
        if not isinstance(data, list) or len(data) != n:
            raise ValueError("one value for each day")
        return [_count(data[place[i]]) for i in range(n)]

    totals = by_day(resp["summaryData"]["totals"])
    nones = [0.0] * n
    # The item without a value has the label that the data view gives it and one of the IDs
    # that the search asked for. A real item with the same text has another ID.
    for row in resp.get("rows") or []:
        if _text(row["value"]) == column.none_label and _text(row["itemId"]) in column.none_ids:
            nones = by_day(row["data"])
            break
    values = []
    for day, total, none in zip(days, totals, nones, strict=True):
        # The column counts events, and no day has more events without a value than events.
        if none > total:
            raise ValueError("more events without a value than events")
        values.append(DailyValue(column.component_id, day, total - none, None, None, None, None))
    return values, []


def _ranked(resp: dict) -> tuple[list[tuple[int, str, float]], int]:
    rows = [
        (n, _text(r["value"]), _count(r["data"][0]))
        for n, r in enumerate(resp.get("rows") or [], start=1)
    ]
    return rows, int(resp.get("totalElements", len(rows)))


def _breakdown(resp: dict) -> tuple[list[tuple[str, list[float]]], list[float]]:
    rows = [(_text(r["value"]), [_count(x) for x in r["data"]]) for r in resp.get("rows") or []]
    totals = [_count(x) for x in (resp.get("summaryData") or {}).get("totals") or []]
    return rows, totals


def parse_trend(resp: dict, columns: list[Column]) -> tuple[list[DailyValue], list[ColumnError]]:
    """The daily values of a trend answer, and the columns that Adobe refused."""
    with _checked():
        return _trend(resp, columns)


def parse_instances(
    resp: dict, column: Column, days: list[date]
) -> tuple[list[DailyValue], list[ColumnError]]:
    """The daily instances of an answer to instances_body, and the error when Adobe refused it.

    A dimension report gives no expected values or anomaly flags, so they stay empty.
    """
    with _checked():
        return _instances(resp, column, days)


def parse_ranked(resp: dict) -> tuple[list[tuple[int, str, float]], int]:
    """The rows of a top items answer as (rank, item, value), and how many items there are.

    Raises RefusedAnswer when Adobe refused its one column."""
    with _checked():
        _refused(resp)
        return _ranked(resp)


def parse_items(resp: dict) -> list[tuple[str, str, float]]:
    """The item ID, the value and the count of each row of a ranked answer.

    Raises RefusedAnswer when Adobe refused its one column."""
    with _checked():
        _refused(resp)
        return [
            (_text(r["itemId"]), _text(r["value"]), _count(r["data"][0]))
            for r in resp.get("rows") or []
        ]


def parse_breakdown(resp: dict) -> tuple[list[tuple[str, list[float]]], list[float]]:
    """The rows of a breakdown answer as (item, values), and the column totals."""
    with _checked():
        return _breakdown(resp)
