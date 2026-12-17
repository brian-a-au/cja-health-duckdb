"""Test doubles for the Adobe client. Shared by the fetch, render and check tests."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from chd.api.client import ApiError

Predicate = Callable[[dict], bool]
Responder = dict | Callable[[dict], dict] | ApiError


class FakeClient:
    """Routes GETs by path and POSTs by a predicate on the body.

    gets:  {path: response}; a response may be a value, a callable(params) or an ApiError.
    posts: [(predicate, response)]; the first matching predicate wins. A response may be a
           dict, a callable(body) -> dict, or an ApiError instance (raised).
    default_post: used when no predicate matches (default: auto_trend for trend bodies).
    Every call is recorded in `calls` as (method, path, body_or_params).
    """

    def __init__(
        self,
        gets: dict[str, Any] | None = None,
        posts: list[tuple[Predicate, Responder]] | None = None,
        default_post: Responder | None = None,
    ):
        self.gets = dict(gets or {})
        self.posts = list(posts or [])
        self.default_post = default_post if default_post is not None else auto_response
        self.calls: list[tuple[str, str, Any]] = []
        self._lock = threading.Lock()

    def _record(self, method: str, path: str, body: Any) -> None:
        with self._lock:
            self.calls.append((method, path, body))

    @staticmethod
    def _answer(resp: Any, arg: Any) -> Any:
        if isinstance(resp, ApiError):
            raise resp
        if callable(resp):
            return resp(arg)
        return resp

    def get(self, path: str, params: dict | None = None) -> Any:
        self._record("GET", path, params)
        if path not in self.gets:
            raise ApiError(404, f"no fake route for GET {path}", "not_found")
        return self._answer(self.gets[path], params)

    def post_report(self, body: dict) -> dict:
        self._record("POST", "/reports", body)
        for pred, resp in self.posts:
            if pred(body):
                return self._answer(resp, body)
        return self._answer(self.default_post, body)

    # Helpers for assertions
    def posted(self) -> list[dict]:
        return [b for m, _, b in self.calls if m == "POST"]

    def trend_bodies(self) -> list[dict]:
        return [b for b in self.posted() if is_trend(b)]


# ---- body predicates ---------------------------------------------------------


def is_trend(body: dict) -> bool:
    """A daily trend. A report that counts the day dimension itself has a search instead."""
    return body.get("dimension") == "variables/daterangeday" and "search" not in body


def is_anomaly_trend(body: dict) -> bool:
    return is_trend(body) and body["settings"].get("includeAnomalyDetection") is True


def metric_ids(body: dict) -> list[str]:
    return [m["id"] for m in body["metricContainer"]["metrics"]]


def is_instances(body: dict) -> bool:
    """A report of a dimension with one column per day, which counts its instances."""
    return "search" in body


def counted_dimension(body: dict) -> str | None:
    """The dimension whose instances the body counts, or None."""
    return body["dimension"] if is_instances(body) else None


def breakdown_dimension(body: dict) -> str | None:
    for f in body["metricContainer"].get("metricFilters", []):
        if f.get("type") == "breakdown":
            return f["dimension"]
    return None


def date_range(body: dict) -> str:
    return next(f["dateRange"] for f in body["globalFilters"] if f["type"] == "dateRange")


# ---- response builders -------------------------------------------------------


def _days(range_str: str) -> list[date]:
    start_s, end_s = range_str.split("/")
    start = datetime.fromisoformat(start_s[:10]).date()
    end = datetime.fromisoformat(end_s[:10]).date()
    return [start + timedelta(days=n) for n in range((end - start).days)]


def trend_response(
    body: dict,
    value: float | Callable[[int], float] = 1.0,
    column_errors: dict[int, str] | None = None,
) -> dict:
    """One row per day in the body's range; every column gets `value`, or value(i) for the
    column i when value is a function.

    A refused column is left out of the data lists and of columnIds, as CJA does. A live check
    on 2026-12-15 showed this: with the columns 0 to 4 and 1 to 3 refused, columnIds was
    ["0", "4"] and each data list held 2 values.
    """
    n = len(body["metricContainer"]["metrics"])
    refused = column_errors or {}
    errors = [
        {"columnId": str(i), "errorCode": code, "errorDescription": f"{code} for column {i}"}
        for i, code in refused.items()
    ]
    kept = [i for i in range(n) if i not in refused]
    rows = [
        {
            # As Adobe writes it: the years since 1900, the month counted from 0, and the day.
            "itemId": f"{d.year - 1900}{d.month - 1:02d}{d.day:02d}",
            "value": f"{d:%b} {d.day}, {d.year}",
            "data": [value(i) if callable(value) else value for i in kept],
        }
        for d in _days(date_range(body))
    ]
    return {
        "columns": {"columnIds": [str(i) for i in kept], "columnErrors": errors},
        "rows": rows,
        "totalElements": len(rows),
    }


def ranked_response(body: dict, items: list[tuple[str, float]] | None = None) -> dict:
    items = items if items is not None else [("Home Page", 10.0), ("Search", 4.0)]
    n = len(body["metricContainer"]["metrics"])
    rows = [{"itemId": str(i), "value": v, "data": [x] * n} for i, (v, x) in enumerate(items, 1)]
    return {
        "rows": rows,
        "totalElements": len(rows),
        "summaryData": {"totals": [sum(x for _, x in items)] * n},
    }


def instances_response(
    body: dict,
    total: float | Callable[[int], float] = 1.0,
    none: float | Callable[[int], float] = 0.0,
    column_error: str | None = None,
    label: str = "No value",
) -> dict:
    """The answer to a dimension report with one column per day, as live CJA gave it on
    2026-12-16. summaryData holds each day's total over all events. The search for the item
    without a value gives that item alone, labeled "No value", when it has events. total and
    none may be functions of the day's column number.
    """
    n = len(body["metricContainer"]["metrics"])
    if column_error:
        return {
            "columns": {
                "columnIds": [],
                "columnErrors": [
                    {"columnId": str(i), "errorCode": column_error, "errorDescription": "refused"}
                    for i in range(n)
                ],
            },
            "rows": [],
            "summaryData": {"totals": [0.0] * n},
        }

    def at(v: float | Callable[[int], float], i: int) -> float:
        return v(i) if callable(v) else v

    nones = [at(none, i) for i in range(n)]
    rows = (
        [{"itemId": body["search"]["itemIds"][0], "value": label, "data": nones}]
        if any(nones)
        else []
    )
    return {
        "rows": rows,
        "totalElements": len(rows),
        "summaryData": {"totals": [at(total, i) for i in range(n)]},
    }


def auto_response(body: dict) -> dict:
    if is_trend(body):
        return trend_response(body)
    if is_instances(body):
        return instances_response(body)
    return ranked_response(body)


# ---- data view fixtures (shape of what live Adobe returned) -----------------

# Standard components that every data view has, and a few custom ones.
STANDARD_METRIC_IDS = [
    "metrics/occurrences",
    "metrics/visits",
    "metrics/visitors",
    "metrics/timespent",
]
CUSTOM_METRIC_IDS = ["metrics/orders", "metrics/revenue", "metrics/signups"]

STANDARD_DIMENSION_IDS = [
    "variables/" + n
    for n in [
        "daterangeday",
        "daterangeweek",
        "daterangemonth",
        "daterangehour",
        "timepartdayofweek",
        "timeparthourofday",
        "sessiontype",
    ]
]
CUSTOM_DIMENSION_IDS = [
    "variables/page",
    "variables/web.webPageDetails.name",
    "variables/marketing.trackingCode",
    "variables/commerce.order.purchaseID",
]
RESTRICTED_METRIC_IDS = STANDARD_METRIC_IDS + CUSTOM_METRIC_IDS
RESTRICTED_DIMENSION_IDS = STANDARD_DIMENSION_IDS + CUSTOM_DIMENSION_IDS


def restricted_metrics() -> list[dict]:
    return [{"id": i, "name": i.split("/")[1], "type": "int"} for i in RESTRICTED_METRIC_IDS]


def restricted_dimensions() -> list[dict]:
    return [{"id": i, "name": i.split("/")[1], "type": "string"} for i in RESTRICTED_DIMENSION_IDS]


def data_view(
    data_view_id: str = "dv_1", name: str = "Test Data view", tz: str = "US/Pacific"
) -> dict:
    return {"id": data_view_id, "name": name, "timezoneDesignator": tz}


def paged(rows: list[dict]) -> dict:
    """One page of a paged list, as the data view endpoints answer."""
    return {"content": rows, "lastPage": True, "totalPages": 1, "number": 0}


def fake_for(
    data_view_id: str,
    metrics: list[dict],
    dimensions: list[dict],
    posts: list[tuple[Predicate, Responder]] | None = None,
    tz: str = "US/Pacific",
    **kw,
) -> FakeClient:
    return FakeClient(
        gets={
            f"/data/dataviews/{data_view_id}": data_view(data_view_id, tz=tz),
            "/data/dataviews": paged([{"id": data_view_id, "name": "Test Data view"}]),
            "/filters": paged([{"id": "s300_abc", "name": "Mobile visits"}]),
            f"/data/dataviews/{data_view_id}/metrics": paged(metrics),
            f"/data/dataviews/{data_view_id}/dimensions": paged(dimensions),
        },
        posts=posts,
        **kw,
    )
