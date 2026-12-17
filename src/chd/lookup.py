"""List data views and segments, and turn a name into an ID."""

from __future__ import annotations

import re
from typing import Any

from chd.api.client import unreadable
from chd.config import ConfigError, OptionNameError
from chd.text import inert

PAGE_SIZE = 1000

# The shape of a segment ID, e.g., s300_5f1a2b9c: "s", the company's number, "_" and letters or
# digits.
SEGMENT_ID = re.compile(r"s[0-9]+_[0-9A-Za-z]+")


def _text(value: Any) -> str:
    """The value when it is text, else "". Adobe's names and IDs are text."""
    return value if isinstance(value, str) else ""


def _all_pages(client: Any, path: str, params: dict, what: str) -> list[dict]:
    """Every row of a paged list. what names the list in an error, e.g., "the data views"."""
    rows: list[dict] = []
    page = 0
    while True:
        body = client.get(path, {**params, "limit": PAGE_SIZE, "page": page})
        if body is None:
            body = {}
        content = body.get("content") if isinstance(body, dict) else None
        if not isinstance(body, dict) or not isinstance(content, (list, type(None))):
            raise unreadable(what)
        rows.extend(r for r in content or [] if isinstance(r, dict))
        # lastPage true ends the list. Else totalPages says whether more pages follow. Without
        # a page count, only a full page can have another one after it, so a list whose
        # answers are wrong still ends.
        total = body.get("totalPages")
        if body.get("lastPage") is True:
            done = True
        elif isinstance(total, int) and not isinstance(total, bool):
            done = page + 1 >= total
        else:
            done = len(content or []) < PAGE_SIZE
        if done:
            return rows
        page += 1


def list_data_views(client: Any) -> list[dict]:
    """Every data view the credential can see, as {"id": data_view_id, "name": name}, by name."""
    rows = _all_pages(client, "/data/dataviews", {"expansion": "name"}, "the list of data views")
    out = [{"id": _text(r.get("id")), "name": _text(r.get("name"))} for r in rows]
    return sorted((r for r in out if r["id"]), key=lambda r: (r["name"].lower(), r["id"]))


def list_segments(client: Any, data_view_id: str) -> list[dict]:
    """The segments the credential can use with this data view, shared ones included, by name."""
    rows = _all_pages(
        client,
        "/filters",
        {"dataIds": data_view_id, "includeType": "all"},
        "the list of segments",
    )
    out = [{"id": _text(r.get("id")), "name": _text(r.get("name"))} for r in rows]
    return sorted((r for r in out if r["id"]), key=lambda r: (r["name"].lower(), r["id"]))


def _pick(
    value: str, rows: list[dict], what: str, hint: str, id_shape: re.Pattern[str] | None = None
) -> str:
    """An exact ID wins. Else a name that matches in any case. Else a value with the shape of
    an ID, when id_shape is given. Else a clear error."""
    for r in rows:
        if r["id"] == value:
            return value
    wanted = value.strip().lower()
    named = [r for r in rows if r["name"].strip().lower() == wanted]
    if len(named) == 1:
        return named[0]["id"]
    if len(named) > 1:
        ids = ", ".join(inert(r["id"]) for r in named)
        raise OptionNameError(
            f"More than one {what} is named {value!r}: {ids}. Use the ID instead."
        )
    if id_shape is not None and id_shape.fullmatch(value):
        return value
    raise OptionNameError(f"No {what} has the ID or name {value!r}. {hint}")


def resolve_data_view(client: Any, value: str, data_views: list[dict] | None = None) -> str:
    """A data view ID from an ID or a name. Pass the data views to save a request."""
    rows = list_data_views(client) if data_views is None else data_views
    return _pick(value, rows, "data view", "Run chd dataviews to list them.")


def resolve_segment(client: Any, data_view_id: str, value: str) -> str:
    """A segment ID from an ID or a name.

    A value with the shape of a segment ID that the list does not hold goes through unchanged,
    because the list may leave out a segment that the credential can still use.
    """
    hint = f"Run chd segments --data-view {inert(data_view_id)} to list them."
    return _pick(value, list_segments(client, data_view_id), "segment", hint, SEGMENT_ID)


_PREFIX = {"dimension": "variables/", "metric": "metrics/"}


# The fields of a data view component that a run reads. The metric list answers HTTP 400 to
# the two fields that only dimensions have, so they are asked for only with dimensions. A live
# check on 2026-12-15 showed this.
COMPONENT_EXPANSION = (
    "description,sourceFieldId,sourceFieldName,sourceFieldType,schemaPath,schemaType,"
    "dataSetIds,dataSetType,type,hidden,hideFromReporting,hasData,fieldDefinition,"
    "includeExcludeSetting,multiValued,segmentable,storageId,tableName,fromGlobalLookup"
)
DIMENSION_ONLY_EXPANSION = ",noValueOptionsSetting,persistenceSetting"


def component_rows(client: Any, data_view_id: str, kind: str, expansion: bool = True) -> list[dict]:
    """Every dimension or metric of the data view, hidden ones included, as Adobe sends them."""
    plural = "dimensions" if kind == "dimension" else "metrics"
    params: dict[str, Any] = {"includeType": "hidden"}
    if expansion:
        params["expansion"] = COMPONENT_EXPANSION + (
            DIMENSION_ONLY_EXPANSION if kind == "dimension" else ""
        )
    return _all_pages(
        client, f"/data/dataviews/{data_view_id}/{plural}", params, f"the list of {plural}"
    )


def list_components(client: Any, data_view_id: str, kind: str) -> list[dict]:
    """Every dimension or metric of the data view, as {"id", "name", "type"}."""
    rows = component_rows(client, data_view_id, kind, expansion=False)
    return [
        {
            "id": r["id"],
            "name": _text(r.get("name")) or r["id"],
            "type": _text(r.get("type")) or None,
        }
        for r in rows
        if isinstance(r, dict) and _text(r.get("id"))
    ]


def resolve_component(client: Any, data_view_id: str, kind: str, value: str) -> dict:
    """A dimension or metric by full ID, short ID (e.g., occurrences) or name.

    Returns {"id", "name", "type"}. An ID match wins over a name match.
    """
    rows = list_components(client, data_view_id, kind)
    text = value.strip()
    ids = {text.lower(), (_PREFIX[kind] + text).lower()}
    for r in rows:
        if r["id"].lower() in ids:
            return r
    named = [r for r in rows if r["name"].strip().lower() == text.lower()]
    if len(named) == 1:
        return named[0]
    if named:
        found = ", ".join(inert(r["id"]) for r in named)
        raise ConfigError(f"More than one {kind} is named {value!r}: {found}. Use the ID instead.")
    raise ConfigError(
        f"No {kind} in data view {inert(data_view_id)} has the ID or name {value!r}. Use the "
        f"component ID or the name shown in Analysis Workspace. chd check --data-view "
        f"{inert(data_view_id)} counts the components the credential can see."
    )
