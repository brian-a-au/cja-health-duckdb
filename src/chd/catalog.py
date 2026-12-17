"""Component catalog: which metrics and dimensions a run checks and how each is counted.

A run checks every dimension and metric of the data view. Each component gets a source tag
that says where its data comes from. The tag decides the group the report shows it in and
whether it can raise alerts by default.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Literal

from chd.api.reports import NO_VALUE, NUMBER_NONE_IDS, Column

# Where a component's data comes from.
# - event: an event dataset. Its daily count shows whether data arrived.
# - summary: a summary dataset. The dataset's own granularity decides what a day means.
# - lookup and profile: the instances count the events that joined to a value, so a drop
#   usually repeats a drop in the event data.
# - derived: a derived field. It falls when the fields it is built from fall.
# - standard: a standard component, e.g., Occurrences, Sessions, People or Day.
SOURCES = ("standard", "event", "summary", "derived", "lookup", "profile")
DATASET_SOURCES = ("event", "summary", "lookup", "profile")
# The tags whose components can raise alerts by default. The values of the others still show.
ALERTS_BY_DEFAULT = frozenset({"event", "summary", "derived", "standard"})
# Standard time dimensions, e.g., Day or Hour, repeat the count of every event, so they are
# left out of alerts by default too. "time" is their name for the --alerts-for option.
TIME = "time"
ALERT_CHOICES = ("lookup", "profile", TIME)
_TIME_PREFIXES = ("variables/daterange", "variables/timepart")

# The group of the standard components, and of the components of more than one dataset.
STANDARD_GROUP = "standard"
SEVERAL_GROUP = "several"
DERIVED_GROUP = "derived"
KIND_WORDS = {"metric": "metrics", "dimension": "dimensions"}
# The start of the series ID of a dataset in daily_values, e.g., "dataset/<dataset ID>". A run
# stores the daily events of each dataset under it. A dataset is not a component.
DATASET_PREFIX = "dataset/"


@dataclass(frozen=True)
class Component:
    id: str
    name: str
    kind: Literal["metric", "dimension"]
    group: str
    number: int | None
    column: Column
    allowed_for_reporting: bool | None
    # Adobe's type for the metric that counts it, e.g. "int", "decimal" or "currency".
    metric_type: str | None = None
    source: str = "standard"
    dataset_ids: tuple[str, ...] = ()
    dataset_type: str | None = None
    schema_path: str | None = None
    source_field: str | None = None
    hidden: bool = False
    alerts: bool = True
    # The components of the run that a derived field is built from, by ID, sorted. Empty for
    # every other component.
    built_from: tuple[str, ...] = ()


@dataclass(frozen=True)
class Dataset:
    id: str
    name: str
    type: str | None


@dataclass(frozen=True)
class Group:
    key: str
    title: str


@dataclass
class Selection:
    """Optional narrowing of the catalog, and the tags whose alerts are turned back on.

    Each pattern is matched, in any case, against the ID, the name and the schema path of a
    component, e.g., "variables/web.*" or "*search*". With include patterns, only components
    that match one are checked. A component that matches an exclude pattern is never checked.
    """

    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    alerts_for: list[str] = field(default_factory=list)


# The types of a dimension whose items have numbers as IDs. A report of such a dimension refuses
# the item ID "No value". A live check on 2026-12-16 found these types.
_NUMBER_TYPES = frozenset({"int", "decimal", "time", "ordered-enum"})


def dimension_column(
    dim_id: str, row: dict | None = None, metric: str = "metrics/occurrences"
) -> Column:
    """A dimension has no count of its own. Its instances are the events where it has a value:
    a report of the dimension with Occurrences, less its item without a value. row is the
    dimension as the list of a data view gives it. It says how the data view names that item,
    and whether the IDs of its items are numbers.
    """
    row = row or {}
    setting = row.get("noValueOptionsSetting")
    label = _text(setting.get("customNoneValue")) if isinstance(setting, dict) else None
    label = label or NO_VALUE
    if row.get("type") in _NUMBER_TYPES:
        ids: tuple[str, ...] = NUMBER_NONE_IDS
    else:
        ids = tuple(dict.fromkeys((label, NO_VALUE)))
    return Column(dim_id, metric, dim_id, none_label=label, none_ids=ids)


def _with_id(rows: list[dict]) -> list[dict]:
    """The entries that are objects with a text ID. Any other entry cannot be checked."""
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"]]


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _name(row: dict, default: str) -> str:
    return _text(row.get("name")) or default


def _dataset_ids(row: dict) -> tuple[str, ...]:
    ids = row.get("dataSetIds")
    if not isinstance(ids, list):
        return ()
    return tuple(sorted({i for i in ids if isinstance(i, str) and i}))


def is_time_dimension(row: dict, kind: str) -> bool:
    if kind != "dimension":
        return False
    return row.get("type") == "time" or str(row.get("id")).startswith(_TIME_PREFIXES)


def source_of(row: dict, datasets: dict[str, Dataset] | None = None) -> str:
    """The source tag of one component, from the fields of the data view's lists.

    A derived field says so in sourceFieldType. A standard component says so too, or has no
    dataset and no schema path. Else the component's own dataset type wins, then the type of
    its first dataset in the connection. A component whose type is still unknown is counted as
    event data, because that is what most datasets hold.
    """
    kind = row.get("sourceFieldType")
    ids = _dataset_ids(row)
    if kind == "derived":
        return "derived"
    if kind == "standard" or (not ids and not _text(row.get("schemaPath"))):
        return "standard"
    own = row.get("dataSetType")
    if own in DATASET_SOURCES:
        return str(own)
    for i in ids:
        found = (datasets or {}).get(i)
        if found is not None and found.type in DATASET_SOURCES:
            return str(found.type)
    return "event"


def _group_base(source: str, ids: tuple[str, ...]) -> str:
    if source == "standard":
        return STANDARD_GROUP
    if len(ids) == 1:
        return "dataset:" + ids[0]
    if len(ids) > 1:
        return SEVERAL_GROUP
    return DERIVED_GROUP if source == "derived" else SEVERAL_GROUP


def _matches(row: dict, patterns: Iterable[str]) -> bool:
    texts = [str(row.get(k) or "").lower() for k in ("id", "name", "schemaPath")]
    return any(fnmatch.fnmatchcase(t, p.lower()) for p in patterns for t in texts if t)


def selected(row: dict, selection: Selection | None) -> bool:
    if selection is None:
        return True
    if selection.include and not _matches(row, selection.include):
        return False
    return not (selection.exclude and _matches(row, selection.exclude))


def _alerts(source: str, time: bool, alerts_for: Iterable[str]) -> bool:
    on = set(alerts_for)
    if time:
        return TIME in on
    return source in ALERTS_BY_DEFAULT or source in on


def left_out_of(
    metrics: list[dict], dimensions: list[dict], selection: Selection | None
) -> list[tuple[str, str, str]]:
    """The ID, name and kind of each component that the selection leaves out, by kind and name.

    The report lists them, so a reader sees what a run did not check.
    """
    out: dict[str, tuple[str, str, str]] = {}
    if selection is None or not (selection.include or selection.exclude):
        return []
    for kind, rows in (("metric", metrics), ("dimension", dimensions)):
        for r in _with_id(rows):
            cid = r["id"]
            if cid not in out and not selected(r, selection):
                out[cid] = (cid, _name(r, cid), kind)
    return sorted(out.values(), key=lambda t: (t[2] != "metric", t[1].lower(), t[0]))


def build_catalog(
    metrics: list[dict],
    dimensions: list[dict],
    datasets: dict[str, Dataset] | None = None,
    selection: Selection | None = None,
) -> list[Component]:
    """Every metric and dimension of the data view that the selection keeps, with its tag.

    A metric is counted as itself. A dimension is counted by its instances, see dimension_column.
    The components are sorted by group, then by name and ID.
    """
    alerts_for = selection.alerts_for if selection else []
    out: dict[str, Component] = {}
    kinds: tuple[tuple[Literal["metric", "dimension"], list[dict]], ...] = (
        ("metric", metrics),
        ("dimension", dimensions),
    )
    for kind, rows in kinds:
        for r in _with_id(rows):
            cid = r["id"]
            if cid in out or not selected(r, selection):
                continue
            source = source_of(r, datasets)
            ids = _dataset_ids(r)
            hide = r.get("hideFromReporting")
            out[cid] = Component(
                id=cid,
                name=_name(r, cid),
                kind=kind,
                group=_group_base(source, ids) + "/" + KIND_WORDS[kind],
                number=None,
                column=Column(cid, cid) if kind == "metric" else dimension_column(cid, r),
                allowed_for_reporting=(not hide) if isinstance(hide, bool) else None,
                metric_type=_text(r.get("type")) if kind == "metric" else None,
                source=source,
                dataset_ids=ids,
                dataset_type=_text(r.get("dataSetType")),
                schema_path=_text(r.get("schemaPath")),
                source_field=_text(r.get("sourceFieldId")),
                hidden=r.get("hidden") is True,
                # Only the standard time dimensions repeat the count of every event. A time
                # field of a dataset, e.g., an order time, alerts like any other dimension.
                alerts=_alerts(
                    source, source == "standard" and is_time_dimension(r, kind), alerts_for
                ),
            )
    sources = built_from(
        list(out.values()), {r["id"]: r for _kind, rows in kinds for r in _with_id(rows)}
    )
    out = {cid: replace(c, built_from=sources.get(cid, ())) for cid, c in out.items()}
    order = {g.key: i for i, g in enumerate(catalog_groups(list(out.values()), datasets))}
    return sorted(out.values(), key=lambda c: (order[c.group], c.name.lower(), c.id))


def _raw_fields(definition: object) -> set[str]:
    """The fields that the steps of a derived field's definition read, e.g., a schema path.

    Each step that reads a field of a dataset has the function raw-field and the field in id.
    A live check on 2026-12-16 showed this for every derived field of one data view.
    """
    steps = definition if isinstance(definition, list) else []
    return {
        s["id"]
        for s in steps
        if isinstance(s, dict) and s.get("func") == "raw-field" and _text(s.get("id"))
    }


def built_from(components: list[Component], rows: dict[str, dict]) -> dict[str, tuple[str, ...]]:
    """The components that each derived field is built from, by the ID of the derived field.

    A derived field is built from a component when one of its steps reads the component's
    schema path or source field. Only components that are not derived count. A derived field
    whose fields match no component of the run is left out.
    """
    plain = [c for c in components if c.source != "derived"]
    out: dict[str, tuple[str, ...]] = {}
    for c in components:
        if c.source != "derived":
            continue
        fields = _raw_fields(rows.get(c.id, {}).get("fieldDefinition"))
        found = sorted(p.id for p in plain if fields & {p.schema_path, p.source_field} - {None})
        if found:
            out[c.id] = tuple(found)
    return out


# The order of the datasets by their kind.
_SOURCE_ORDER = {s: i for i, s in enumerate(DATASET_SOURCES)}


def _title(base: str, kind_word: str, datasets: dict[str, Dataset]) -> tuple[tuple, str]:
    """The sort key and the title of one group, e.g., "Metrics from Web (event dataset)"."""
    kinds = kind_word.capitalize()
    if base == STANDARD_GROUP:
        return (0,), f"Standard {kind_word}"
    if base == DERIVED_GROUP:
        return (6,), f"Derived {kind_word}"
    if base == SEVERAL_GROUP:
        return (7,), f"{kinds} from several datasets"
    did = base.removeprefix("dataset:")
    ds = datasets.get(did)
    name = ds.name if ds is not None else did
    kind = ds.type if ds is not None else None
    title = f"{kinds} from {name} ({kind} dataset)" if kind else f"{kinds} from {name}"
    return (1 + _SOURCE_ORDER.get(kind or "", 4), name.lower(), did), title


def catalog_groups(
    components: list[Component], datasets: dict[str, Dataset] | None = None
) -> list[Group]:
    """The groups of the components in report order, each with its title.

    A group is one dataset, or the standard components, and one kind: e.g., the metrics of
    one event dataset. Standard components come first, then the event, summary, lookup and
    profile datasets by name, then derived fields and the components of several datasets.
    Within each, metrics come before dimensions.
    """
    known = datasets or {}
    seen: dict[str, tuple[tuple, str]] = {}
    for c in components:
        if c.group in seen:
            continue
        base, kind_word = c.group.rsplit("/", 1)
        order, title = _title(base, kind_word, known)
        seen[c.group] = ((*order, kind_word != "metrics"), title)
    ordered = sorted(seen.items(), key=lambda kv: kv[1][0])
    return [Group(key, title) for key, (_order, title) in ordered]


def datasets_of(connection: object) -> dict[str, Dataset]:
    """The datasets of a connection lookup, by ID. An entry that cannot be read is left out."""
    rows = connection.get("dataSets") if isinstance(connection, dict) else None
    out: dict[str, Dataset] = {}
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        did = _text(r.get("dataSetId"))
        if did:
            out[did] = Dataset(did, _text(r.get("name")) or did, _text(r.get("type")))
    return out
