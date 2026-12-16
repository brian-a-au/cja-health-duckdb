import json
from pathlib import Path

import pytest

from chd.api.reports import Column
from chd.catalog import (
    Component,
    Selection,
    build_catalog,
    catalog_groups,
    datasets_of,
    is_time_dimension,
    source_of,
)

# Synthetic data view lists. Their fields follow what two live data views answered on
# 2026-12-15. Every ID and name in it is made up.
FIX = json.loads(
    (Path(__file__).parent / "fixtures" / "dataview_components.json").read_text(encoding="utf-8")
)
DATASETS = datasets_of(FIX["connection"])


def catalog(selection=None, datasets=DATASETS):
    return build_catalog(FIX["metrics"], FIX["dimensions"], datasets, selection)


def by_id(selection=None):
    return {c.id: c for c in catalog(selection)}


def test_every_component_is_checked():
    assert len(catalog()) == len(FIX["metrics"]) + len(FIX["dimensions"])


def test_a_metric_is_counted_as_itself_and_a_dimension_with_an_exists_segment():
    c = by_id()
    assert c["metrics/commerce.order.priceTotal"].column == Column(
        "metrics/commerce.order.priceTotal", "metrics/commerce.order.priceTotal"
    )
    assert c["metrics/commerce.order.priceTotal"].metric_type == "decimal"
    page = c["variables/web.webPageDetails.name"]
    assert page.column == Column(page.id, "metrics/occurrences", page.id)
    assert page.kind == "dimension" and page.metric_type is None


@pytest.mark.parametrize(
    ("cid", "source"),
    [
        ("metrics/occurrences", "standard"),
        ("variables/daterangeday", "standard"),
        ("variables/sessiontype", "standard"),
        ("variables/web.webPageDetails.name", "event"),
        ("variables/_acme.loyalty.tier", "profile"),
        ("metrics/_acme.loyalty.points", "profile"),
        ("variables/_acme.product.category", "lookup"),
        ("metrics/_acme.sales.amount", "summary"),
        # No dataSetType of its own: the type of its dataset in the connection.
        ("variables/_acme.region", "summary"),
        ("variables/derived_channel", "derived"),
    ],
)
def test_each_component_is_tagged_by_where_its_data_comes_from(cid, source):
    assert by_id()[cid].source == source


def test_an_unknown_dataset_type_counts_as_event_data():
    row = {"id": "variables/x", "schemaPath": "x", "dataSetIds": ["ds_none"]}
    assert source_of(row, DATASETS) == "event"
    assert source_of(row) == "event"
    adhoc = {"id": "variables/y", "schemaPath": "y", "dataSetIds": ["ds_adhoc"]}
    assert source_of(adhoc, DATASETS) == "event"


def test_a_component_without_dataset_or_schema_path_is_standard():
    assert source_of({"id": "metrics/visitors"}) == "standard"


@pytest.mark.parametrize(
    ("cid", "alerts"),
    [
        ("metrics/occurrences", True),
        ("variables/sessiontype", True),
        ("variables/web.webPageDetails.name", True),
        ("metrics/_acme.sales.amount", True),
        ("variables/derived_channel", True),
        ("variables/daterangeday", False),
        ("variables/daterangehour", False),
        ("variables/_acme.loyalty.tier", False),
        ("metrics/_acme.loyalty.points", False),
        ("variables/_acme.product.category", False),
    ],
)
def test_lookup_profile_and_time_dimensions_raise_no_alerts_by_default(cid, alerts):
    assert by_id()[cid].alerts is alerts


def test_alerts_for_turns_each_kind_back_on():
    c = by_id(Selection(alerts_for=["profile", "time"]))
    assert c["variables/_acme.loyalty.tier"].alerts
    assert c["variables/daterangeday"].alerts
    assert not c["variables/_acme.product.category"].alerts
    assert by_id(Selection(alerts_for=["lookup"]))["variables/_acme.product.category"].alerts


def test_a_time_dimension_is_known_by_its_type_or_its_id():
    assert is_time_dimension({"id": "variables/x", "type": "time"}, "dimension")
    assert is_time_dimension({"id": "variables/timepartdayofweek"}, "dimension")
    assert not is_time_dimension({"id": "variables/daterangeday"}, "metric")
    assert not is_time_dimension({"id": "variables/page", "type": "string"}, "dimension")


def test_the_fields_of_each_component_are_kept():
    c = by_id()["variables/_acme.searchTerm"]
    assert c.dataset_ids == ("ds_app", "ds_web")
    assert c.dataset_type == "event"
    assert c.schema_path == "_acme.searchTerm"
    assert c.source_field == "_acme.searchTerm"
    assert c.hidden is False
    assert c.allowed_for_reporting is True
    # hideFromReporting is the opposite of allowed for reporting.
    assert by_id()["variables/_acme.app.screen"].allowed_for_reporting is False
    # A list without the field says nothing.
    assert by_id()["variables/_acme.region"].allowed_for_reporting is None


def test_groups_are_by_dataset_first_and_kind_second():
    groups = catalog_groups(catalog(), DATASETS)
    assert [g.title for g in groups] == [
        "Standard metrics",
        "Standard dimensions",
        "Dimensions from App events (event dataset)",
        "Metrics from Web events (event dataset)",
        "Dimensions from Web events (event dataset)",
        "Metrics from Daily sales (summary dataset)",
        "Dimensions from Daily sales (summary dataset)",
        "Dimensions from Product catalog (lookup dataset)",
        "Metrics from CRM profiles (profile dataset)",
        "Dimensions from CRM profiles (profile dataset)",
        "Dimensions from several datasets",
    ]
    assert groups[3].key == "dataset:ds_web/metrics"


def test_components_follow_the_order_of_their_groups_then_their_names():
    out = catalog()
    order = [g.key for g in catalog_groups(out, DATASETS)]
    keys = [order.index(c.group) for c in out]
    assert keys == sorted(keys)
    web = [c.name for c in out if c.group == "dataset:ds_web/dimensions"]
    assert web == ["Channel Group", "Page Name", "Tracking Code"]


def test_without_the_connection_a_group_shows_the_dataset_id():
    out = catalog(datasets={})
    titles = [g.title for g in catalog_groups(out)]
    assert "Metrics from ds_web" in titles
    # The type of a component's own dataset still tags it.
    assert {c.id: c for c in out}["variables/_acme.loyalty.tier"].source == "profile"
    # Without a type, a dataset's components count as event data.
    assert {c.id: c for c in out}["variables/_acme.region"].source == "event"


def test_derived_fields_without_a_dataset_get_their_own_group():
    row = {"id": "variables/d", "name": "D", "sourceFieldType": "derived", "schemaPath": "d"}
    out = build_catalog([], [row])
    assert out[0].group == "derived/dimensions"
    assert [g.title for g in catalog_groups(out)] == ["Derived dimensions"]


def test_a_component_of_another_kind_without_a_dataset_goes_to_several():
    row = {"id": "variables/e", "name": "E", "sourceFieldType": "custom", "schemaPath": "e"}
    assert build_catalog([], [row])[0].group == "several/dimensions"


@pytest.mark.parametrize(
    ("selection", "count"),
    [
        (Selection(include=["variables/web.*"]), 1),
        (Selection(include=["*TRACKING*"]), 1),
        (Selection(include=["_acme.*"]), 7),
        (Selection(exclude=["variables/*"]), 6),
        (Selection(include=["metrics/*"], exclude=["*loyalty*"]), 5),
    ],
)
def test_include_and_exclude_patterns_match_id_name_or_schema_path(selection, count):
    assert len(catalog(selection)) == count


def test_entries_that_cannot_be_read_are_left_out():
    rows = [None, "x", {"id": ""}, {"id": 5}, {"name": "no id"}, {"id": "metrics/a"}]
    assert [c.id for c in build_catalog(rows, [])] == ["metrics/a"]


def test_the_same_id_twice_gives_one_component():
    out = build_catalog([{"id": "metrics/a", "name": "A"}, {"id": "metrics/a", "name": "B"}], [])
    assert [(c.id, c.name) for c in out] == [("metrics/a", "A")]


def test_a_missing_name_falls_back_to_the_id():
    assert build_catalog([{"id": "metrics/a"}], [])[0].name == "metrics/a"


def test_datasets_of_reads_only_entries_with_an_id():
    assert set(DATASETS) == {"ds_web", "ds_app", "ds_crm", "ds_products", "ds_sales", "ds_adhoc"}
    assert DATASETS["ds_sales"].type == "summary"
    assert datasets_of(None) == {} and datasets_of({"dataSets": "x"}) == {}
    assert datasets_of({"dataSets": [{"dataSetId": "d"}]})["d"].name == "d"


def test_component_defaults_describe_a_standard_component():
    c = Component("metrics/a", "A", "metric", "standard/metrics", None, Column("a", "a"), None)
    assert (c.source, c.alerts, c.dataset_ids, c.hidden) == ("standard", True, (), False)


def test_the_components_a_selection_leaves_out_are_listed_by_kind_and_name():
    from chd.catalog import left_out_of

    metrics = [{"id": "metrics/b", "name": "b"}, {"id": "metrics/a", "name": "A"}, None]
    dimensions = [{"id": "variables/c", "name": "C"}, {"id": "variables/k", "name": "Keep"}]
    selection = Selection(exclude=["metrics/*", "variables/c"])
    assert left_out_of(metrics, dimensions, selection) == [
        ("metrics/a", "A", "metric"),
        ("metrics/b", "b", "metric"),
        ("variables/c", "C", "dimension"),
    ]
    # Without a pattern nothing is left out, also when the tags of the alerts change.
    assert left_out_of(metrics, dimensions, None) == []
    assert left_out_of(metrics, dimensions, Selection(alerts_for=["time"])) == []
