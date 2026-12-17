"""Answers the open questions of the build plan on one real CJA data view.

Run it by hand. It never runs in CI. Every request only reads from Adobe. The only requests
with a body are the token request and POST /reports, and a report only reads data.

    python3 scripts/spike.py --config ../cja_auto_sdr/config.json

It writes spike-output/answers.json, which .gitignore covers. The "shareable" part holds only
field names, types, counts and HTTP statuses. The "local_only" part can hold component IDs, so
never commit it. The script prints no credential value and stores none.

It uses only the standard library.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

IMS_TOKEN_URL = "https://ims-na1.adobelogin.com/ims/token/v3"
BASE = "https://cja.adobe.io"
TIMEOUT = 120
COMPONENT_EXPANSION = (
    "description,sourceFieldId,segmentable,required,hideFromReporting,hidden,"
    "includeExcludeSetting,fieldDefinition,storageId,"
    "tableName,dataSetIds,dataSetType,type,schemaPath,hasData,sourceFieldName,schemaType,"
    "sourceFieldType,fromGlobalLookup,multiValued,precision"
)
# Only dimensions take these two. cjapy leaves them out of the metric list, which is a 400.
DIMENSION_ONLY_EXPANSION = ",noValueOptionsSetting,persistenceSetting"
# Fields whose values are Adobe's own words, not customer values. Their values are counted.
ENUM_FIELDS = (
    "type",
    "dataSetType",
    "schemaType",
    "sourceFieldType",
    "hidden",
    "hideFromReporting",
    "hasData",
    "fromGlobalLookup",
    "multiValued",
    "segmentable",
)
ANOMALY_FIELDS = ("dataAnomalyDetected", "dataExpected", "dataUpperBound", "dataLowerBound")


class Api:
    def __init__(self, creds: dict[str, str]):
        self.creds = creds
        self.token = ""
        self.calls = 0
        self.rate_headers: Counter[str] = Counter()

    def sign_in(self) -> int:
        form = urllib.parse.urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": self.creds["client_id"],
                "client_secret": self.creds["secret"],
                "scope": ",".join(s.strip() for s in self.creds["scopes"].split(",")),
            }
        ).encode()
        status, body, _ = self._send(urllib.request.Request(IMS_TOKEN_URL, data=form))
        if status == 200 and isinstance(body, dict):
            self.token = str(body.get("access_token") or "")
        return status

    def get(self, path: str, params: dict | None = None) -> tuple[int, Any, float]:
        url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
        return self._send(urllib.request.Request(url, headers=self._headers()))

    def report(self, body: dict) -> tuple[int, Any, float]:
        data = json.dumps(body).encode()
        headers = {**self._headers(), "Content-Type": "application/json"}
        return self._send(urllib.request.Request(BASE + "/reports", data=data, headers=headers))

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": "Bearer " + self.token,
            "x-api-key": self.creds["client_id"],
            "x-gw-ims-org-id": self.creds["org_id"],
            "Accept": "application/json",
        }

    def _send(self, request: urllib.request.Request) -> tuple[int, Any, float]:
        self.calls += 1
        start = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as resp:
                status, raw, headers = resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            status, raw, headers = e.code, e.read(), e.headers
        except (urllib.error.URLError, TimeoutError) as e:
            return 0, {"network_error": type(e).__name__}, time.monotonic() - start
        for name in headers:
            if "rate" in name.lower() or name.lower() == "retry-after":
                self.rate_headers[name.lower()] += 1
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        return status, body, round(time.monotonic() - start, 2)


def shape(value: Any) -> str:
    if isinstance(value, list):
        inner = sorted({shape(v) for v in value}) or ["empty"]
        return "list[" + "|".join(inner) + "]"
    if isinstance(value, dict):
        return "object{" + ",".join(sorted(value)) + "}"
    return "null" if value is None else type(value).__name__


def describe(items: list[dict]) -> dict:
    """Field names, the type of each field, and the counted values of Adobe's own enums."""
    fields: dict[str, Counter[str]] = {}
    enums: dict[str, Counter[str]] = {}
    for item in items:
        for key, value in item.items():
            kind = shape(value)
            # The keys of a free object, e.g., a field definition, can hold customer names.
            fields.setdefault(key, Counter())["object" if kind.startswith("object") else kind] += 1
            if key in ENUM_FIELDS and not isinstance(value, (list, dict)):
                enums.setdefault(key, Counter())[str(value)] += 1
    return {
        "count": len(items),
        "fields": {k: dict(v) for k, v in sorted(fields.items())},
        "enums": {k: dict(v) for k, v in sorted(enums.items())},
    }


def profile(item: dict) -> str:
    """One line that says where a component's data comes from, with no customer value."""
    datasets = item.get("dataSetIds") or []
    return (
        f"dataSetType={item.get('dataSetType')} schemaType={item.get('schemaType')} "
        f"datasets={min(len(datasets), 2)}{'+' if len(datasets) > 2 else ''} "
        f"sourceFieldId={'yes' if item.get('sourceFieldId') else 'no'} "
        f"schemaPath={'yes' if item.get('schemaPath') else 'no'} "
        f"fieldDefinition={'yes' if item.get('fieldDefinition') else 'no'}"
    )


def pages(api: Api, path: str, params: dict) -> tuple[int, list[dict], dict]:
    items: list[dict] = []
    envelope: dict = {}
    for page in range(200):
        status, body, _ = api.get(path, {**params, "page": page})
        if status != 200 or not isinstance(body, dict):
            if isinstance(body, dict):
                envelope = {
                    "error_code": str(body.get("errorCode") or body.get("error_code")),
                    "error_text": str(body.get("errorDescription") or body.get("message"))[:300],
                }
            return status, items, envelope
        envelope = {k: shape(v) for k, v in body.items() if k != "content"}
        items += [c for c in body.get("content") or [] if isinstance(c, dict)]
        if body.get("lastPage", True):
            break
    return 200, items, envelope


def date_range(days: int) -> str:
    end = date.today()
    start = end - timedelta(days=days)
    return f"{start.isoformat()}T00:00:00.000/{end.isoformat()}T00:00:00.000"


def exists_filter(fid: str, dimension: str, context: str) -> dict:
    return {
        "id": fid,
        "type": "segment",
        "segmentDefinition": {
            "func": "segment",
            "version": [1, 0, 0],
            "container": {
                "func": "container",
                "context": context,
                "pred": {"func": "exists", "val": {"func": "attr", "name": dimension}},
            },
        },
    }


def trend(
    data_view: str,
    key: str = "dataId",
    dimensions: list[str] | None = None,
    context: str = "event",
    settings: dict | None = None,
    days: int = 14,
) -> dict:
    metrics: list[dict] = []
    filters: list[dict] = []
    for i, dimension in enumerate(dimensions or [None]):  # type: ignore[list-item]
        metric: dict = {"columnId": str(i), "id": "metrics/occurrences"}
        if dimension:
            metric["filters"] = [f"f{i}"]
            filters.append(exists_filter(f"f{i}", dimension, context))
        metrics.append(metric)
    container: dict = {"metrics": metrics}
    if filters:
        container["metricFilters"] = filters
    return {
        key: data_view,
        "globalFilters": [{"type": "dateRange", "dateRange": date_range(days)}],
        "metricContainer": container,
        "dimension": "variables/daterangeday",
        "settings": {"limit": 400, "dimensionSort": "asc", **(settings or {})},
    }


def scrub(text: Any, secrets: list[str]) -> str:
    out = str(text or "")[:300]
    for n, secret in enumerate(s for s in secrets if s):
        out = out.replace(secret, f"<id{n}>")
    return out


def report_result(status: int, body: Any, seconds: float, hide: list[str]) -> dict:
    result: dict = {"status": status, "seconds": seconds}
    if not isinstance(body, dict):
        return result
    rows = body.get("rows") or []
    result["rows"] = len(rows)
    result["top_level_fields"] = sorted(body)
    if rows and isinstance(rows[0], dict):
        result["row_fields"] = sorted(rows[0])
        result["anomaly_fields"] = [f for f in ANOMALY_FIELDS if f in rows[0]]
        result["nonzero_columns"] = sum(
            1 for i in range(len(rows[0].get("data") or [])) if any(r["data"][i] for r in rows)
        )
    errors = (body.get("columns") or {}).get("columnErrors") or []
    if errors:
        result["column_errors"] = dict(Counter(str(e.get("errorCode")) for e in errors))
        result["column_error_text"] = scrub(errors[0].get("errorDescription"), hide)
    if status != 200:
        result["error_code"] = body.get("errorCode")
        result["error_text"] = scrub(body.get("errorDescription") or body.get("message"), hide)
    return result


def column_totals(body: Any) -> list[float]:
    """The sum of each column over the day rows."""
    rows = (body.get("rows") or []) if isinstance(body, dict) else []
    if not rows:
        return []
    width = len(rows[0].get("data") or [])
    return [sum(float(r["data"][i] or 0) for r in rows) for i in range(width)]


def _value_is_a_day(row: Any) -> bool:
    """Whether the label of a row reads as a day, e.g., "Nov 6, 2026"."""
    try:
        datetime.strptime(row["value"], "%b %d, %Y")
    except (KeyError, TypeError, ValueError):
        return False
    return True


def _item_id_is_a_day(row: Any) -> bool:
    """Whether the item ID of a row reads as a day in Adobe's form, e.g., "1261006"."""
    try:
        s = str(row["itemId"])
        date(1900 + int(s[:3]), int(s[3:5]) + 1, int(s[5:7]))
    except (KeyError, TypeError, ValueError):
        return False
    return True


def day_rows(body: Any) -> dict:
    rows = body.get("rows") or [] if isinstance(body, dict) else []
    by_value = sum(1 for row in rows if _value_is_a_day(row))
    by_item = sum(1 for row in rows if _item_id_is_a_day(row))
    sample = rows[0] if rows else {}
    return {
        "rows": len(rows),
        "value_parses": by_value,
        "item_id_parses": by_item,
        "first_value_shape": re.sub(r"\d", "9", str(sample.get("value"))),
        "first_item_id_shape": re.sub(r"\d", "9", str(sample.get("itemId"))),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", required=True, help="A config.json with the four fields.")
    parser.add_argument("--data-view", help="A data view ID. Without it, one is picked at random.")
    parser.add_argument("--no-burst", action="store_true", help="Skip the rate limit check.")
    parser.add_argument("--out", default="spike-output/answers.json")
    args = parser.parse_args()

    creds = json.loads(Path(args.config).read_text())
    api = Api(creds)
    share: dict = {"ran_at": datetime.now(UTC).isoformat(timespec="seconds")}
    local: dict = {}
    share["sign_in_status"] = api.sign_in()
    if not api.token:
        raise SystemExit(f"Sign-in failed with HTTP {share['sign_in_status']}.")

    status, views, envelope = pages(api, "/data/dataviews", {"limit": 100, "expansion": "name"})
    share["data_views"] = {"status": status, "count": len(views), "envelope": envelope}
    data_view = args.data_view or random.choice(views)["id"]
    hide = [data_view]
    print(f"Signed in. {len(views)} data views. Checking one of them.")

    expansion = "name,parentDataGroupId,timezoneDesignator,currentTimezoneOffset,containerNames"
    status, view, _ = api.get(f"/data/dataviews/{data_view}", {"expansion": expansion})
    view = view if isinstance(view, dict) else {}
    containers = view.get("containerNames")
    share["data_view"] = {
        "status": status,
        "fields": {k: shape(v) for k, v in view.items()},
        "timezone_looks_like_zoneinfo": "/" in str(view.get("timezoneDesignator")),
        "container_name_keys": sorted(containers) if isinstance(containers, dict) else None,
    }
    local["timezone"] = view.get("timezoneDesignator")
    local["container_names"] = containers

    connection = view.get("parentDataGroupId")
    if connection:
        hide.append(str(connection))
        status, conn, _ = api.get(
            f"/data/connections/{connection}", {"expansion": "name,dataSets,sandboxName"}
        )
        sets = (conn.get("dataSets") or []) if isinstance(conn, dict) else []
        share["connection"] = {
            "status": status,
            "fields": {k: shape(v) for k, v in conn.items()} if isinstance(conn, dict) else None,
            "datasets": describe([s for s in sets if isinstance(s, dict)]),
        }

    components: dict[str, list[dict]] = {}
    for kind in ("dimensions", "metrics"):
        status, items, envelope = pages(
            api,
            f"/data/dataviews/{data_view}/{kind}",
            {
                "expansion": COMPONENT_EXPANSION
                + (DIMENSION_ONLY_EXPANSION if kind == "dimensions" else ""),
                "includeType": "hidden",
                "limit": 1000,
            },
        )
        components[kind] = items
        share[kind] = {"status": status, "envelope": envelope, **describe(items)}
        share[kind]["profiles"] = dict(Counter(profile(i) for i in items).most_common())
        share[kind]["id_prefixes"] = dict(Counter(str(i.get("id")).split("/")[0] for i in items))
        # A component with no dataset and no source field is likely a standard component.
        local[kind + "_without_dataset"] = sorted(
            str(i.get("id")) for i in items if not i.get("dataSetIds")
        )
        local[kind + "_source_field_samples"] = sorted(
            {str(i.get("sourceFieldId")) for i in items if i.get("sourceFieldId")}
        )[:40]
        print(f"{len(items)} {kind}.")

    reports: dict = {}
    for key in ("dataId", "rsid"):
        s, b, t = api.report(trend(data_view, key=key))
        reports[f"plain_trend_with_{key}"] = report_result(s, b, t, hide)
        if s == 200:
            reports["day_rows"] = day_rows(b)
    key = "rsid" if reports["plain_trend_with_dataId"]["status"] != 200 else "dataId"
    share["report_target_key"] = key
    local["data_view_id"] = data_view
    s, b, _ = api.report(trend(data_view, key))
    plain = column_totals(b)

    s, b, t = api.report(trend(data_view, key, settings={"includeAnomalyDetection": True}, days=40))
    reports["anomaly_detection"] = report_result(s, b, t, hide)
    for behavior in ("exclude-nones", "return-nones"):
        s, b, t = api.report(trend(data_view, key, settings={"nonesBehavior": behavior}))
        reports[f"nones_behavior_{behavior}"] = report_result(s, b, t, hide)

    dims = [str(d["id"]) for d in components["dimensions"] if d.get("id")]
    with_data = [str(d["id"]) for d in components["dimensions"] if d.get("dataSetIds")]
    random.shuffle(with_data)
    probe = (with_data or dims)[:1]
    for context in ("hits", "event", "visits", "session", "visitors", "person", "no-such-context"):
        s, b, t = api.report(trend(data_view, key, dimensions=probe, context=context))
        reports[f"exists_filter_context_{context}"] = report_result(s, b, t, hide + probe)
        # Filtered total over the plain Occurrences total. 1.0 means the filter did nothing.
        totals = column_totals(b)
        if s == 200 and plain and plain[0] and totals:
            ratio = round(totals[0] / plain[0], 4)
            reports[f"exists_filter_context_{context}"]["share_of_plain_total"] = ratio
    good = next(
        (c for c in ("event", "hits") if reports[f"exists_filter_context_{c}"]["status"] == 200),
        "event",
    )
    share["exists_context_used_for_batches"] = good

    pool = (with_data or dims) * 4
    for size in (5, 10, 20, 40, 80):
        if len(pool) < size:
            break
        s, b, t = api.report(trend(data_view, key, dimensions=pool[:size], context=good))
        reports[f"batch_of_{size}"] = report_result(s, b, t, hide + pool[:size])
        totals = column_totals(b)
        if s == 200 and plain and plain[0] and totals:
            reports[f"batch_of_{size}"]["columns_equal_to_plain_total"] = sum(
                1 for x in totals if x == plain[0]
            )
        if s != 200:
            break

    dataset_like = [d for d in dims if "dataset" in d.lower()]
    local["dataset_like_dimensions"] = dataset_like
    share["dataset_like_dimension_count"] = len(dataset_like)
    for n, dimension in enumerate(dataset_like[:3]):
        body = trend(data_view, key)
        body["dimension"] = dimension
        s, b, t = api.report(body)
        reports[f"events_by_dataset_dimension_{n}"] = report_result(s, b, t, hide + dataset_like)

    if not args.no_burst:
        statuses: Counter[str] = Counter()
        start = time.monotonic()
        for _ in range(16):
            s, b, _ = api.get(f"/data/dataviews/{data_view}")
            code = b.get("errorCode") or b.get("error_code") if isinstance(b, dict) else None
            statuses[f"{s}" + (f" {code}" if s != 200 and code else "")] += 1
        share["burst_of_16_gets"] = {
            "statuses": dict(statuses),
            "seconds": round(time.monotonic() - start, 2),
        }

    share["reports"] = reports
    share["rate_limit_headers_seen"] = dict(api.rate_headers)
    share["requests_made"] = api.calls
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"shareable": share, "local_only": local}, indent=2) + "\n")
    print(f"Wrote {out} after {api.calls} requests.")


if __name__ == "__main__":
    main()
