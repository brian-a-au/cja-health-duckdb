import json
from datetime import date
from pathlib import Path

import pytest

from chd.api.reports import (
    NUMBER_NONE_IDS,
    Column,
    MalformedResponse,
    breakdown_body,
    instances_body,
    parse_breakdown,
    parse_instances,
    parse_ranked,
    parse_trend,
    top_items_body,
    trend_body,
)

FIX = Path(__file__).parent / "fixtures"
RANGE = "2026-08-08T00:00:00.000/2026-11-08T00:00:00.000"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def test_trend_body_shape():
    cols = [Column("metrics/orders", "metrics/orders")]
    b = trend_body("dv_x", RANGE, cols, None, True)
    # CJA takes the data view as dataId. It answers HTTP 400 to rsid ("DataId was null").
    assert b["dataId"] == "dv_x" and "rsid" not in b
    assert b["dimension"] == "variables/daterangeday"
    assert b["settings"] == {"limit": 400, "dimensionSort": "asc", "includeAnomalyDetection": True}
    assert b["metricContainer"] == {"metrics": [{"columnId": "0", "id": "metrics/orders"}]}
    assert len(b["globalFilters"]) == 1 and b["globalFilters"][0]["type"] == "dateRange"
    assert b["globalFilters"][0]["dateRange"] == RANGE


def test_a_trend_never_counts_a_dimension_and_sends_no_segment():
    # A dimension is counted with instances_body, so no request needs a segment.
    page = Column("variables/page", "metrics/occurrences", exists_dimension="variables/page")
    with pytest.raises(ValueError, match="instances_body"):
        trend_body("dv_x", RANGE, [page], None, True)


DAYS = [date(2026, 11, 5), date(2026, 11, 6), date(2026, 11, 7)]


def test_instances_body_has_one_column_for_each_day_and_searches_for_no_value():
    col = Column("variables/page", "metrics/occurrences", "variables/page")
    b = instances_body("dv_x", DAYS, col, "s300_x")
    assert b["dataId"] == "dv_x" and b["dimension"] == "variables/page"
    assert b["globalFilters"] == [
        {"type": "dateRange", "dateRange": "2026-11-05T00:00:00.000/2026-11-08T00:00:00.000"},
        {"type": "segment", "segmentId": "s300_x"},
    ]
    mc = b["metricContainer"]
    assert mc["metrics"] == [
        {"columnId": str(i), "id": "metrics/occurrences", "filters": [f"d{i}"]} for i in range(3)
    ]
    assert mc["metricFilters"][1] == {
        "id": "d1",
        "type": "dateRange",
        "dateRange": "2026-11-06T00:00:00.000/2026-11-07T00:00:00.000",
    }
    assert b["search"] == {"itemIds": ["No value"]}
    assert b["settings"]["nonesBehavior"] == "return-nones"
    # No part of the body is a segment definition.
    assert "segmentDefinition" not in json.dumps(b)


def test_instances_body_needs_a_dimension():
    with pytest.raises(ValueError, match="dimension"):
        instances_body("dv_x", DAYS, Column("metrics/orders", "metrics/orders"), None)


def _instances(rows, totals=(100.0, 120.0, 90.0)):
    return {"rows": rows, "summaryData": {"totals": list(totals)}}


def test_instances_are_the_total_less_the_item_without_a_value():
    col = Column("variables/page", "metrics/occurrences", "variables/page")
    rows = [{"itemId": "No value", "value": "No value", "data": [10.0, 0.0, 90.0]}]
    values, errors = parse_instances(_instances(rows), col, DAYS)
    assert errors == []
    assert [(v.day, v.value) for v in values] == list(zip(DAYS, [90.0, 120.0, 0.0], strict=True))
    # A dimension report gives no expected values or flags.
    assert all(v.expected is None and v.anomaly is None for v in values)


def test_without_an_item_without_a_value_every_event_counts():
    col = Column("variables/page", "metrics/occurrences", "variables/page")
    values, _ = parse_instances(_instances([]), col, DAYS)
    assert [v.value for v in values] == [100.0, 120.0, 90.0]


def test_only_the_item_with_the_label_of_no_value_is_left_out():
    # A dimension of numbers searches for the ID 0 too, and 0 can be a real value, e.g.,
    # "less than 1 minute". Only the item labeled as the data view names "No value" is left out.
    col = Column(
        "variables/duration",
        "metrics/occurrences",
        "variables/duration",
        none_label="Unknown",
        none_ids=NUMBER_NONE_IDS,
    )
    rows = [
        {"itemId": "0", "value": "less than 1 minute", "data": [5.0, 5.0, 5.0]},
        {"itemId": "9223372036854775808", "value": "Unknown", "data": [1.0, 2.0, 3.0]},
    ]
    values, _ = parse_instances(_instances(rows), col, DAYS)
    assert [v.value for v in values] == [99.0, 118.0, 87.0]


def test_a_refused_dimension_report_is_one_error():
    col = Column("variables/page", "metrics/occurrences", "variables/page")
    resp = {
        "columns": {
            "columnErrors": [
                {"columnId": "0", "errorCode": "unauthorized_dimension", "errorDescription": "no"},
                {"columnId": "1", "errorCode": "unauthorized_dimension", "errorDescription": "no"},
            ]
        },
        "rows": [],
    }
    values, errors = parse_instances(resp, col, DAYS)
    assert values == []
    assert [(e.component_id, e.error_code) for e in errors] == [
        ("variables/page", "unauthorized_dimension")
    ]


def test_a_real_item_with_the_text_of_no_value_is_not_left_out():
    # The data view names the item without a value "Unspecified", and a real item has the same
    # text. Only the item with an ID that the search asked for is the one without a value.
    col = Column(
        "variables/s",
        "metrics/occurrences",
        "variables/s",
        none_label="Unspecified",
        none_ids=("Unspecified", "No value"),
    )
    rows = [
        {"itemId": "3141592653", "value": "Unspecified", "data": [30.0, 30.0, 30.0]},
        {"itemId": "No value", "value": "Unspecified", "data": [5.0, 5.0, 5.0]},
    ]
    values, _ = parse_instances(_instances(rows), col, DAYS)
    assert [v.value for v in values] == [95.0, 115.0, 85.0]


def test_the_values_of_a_day_are_read_by_the_column_id():
    col = Column("variables/page", "metrics/occurrences", "variables/page")
    resp = _instances(
        [{"itemId": "No value", "value": "No value", "data": [3.0, 2.0, 1.0]}],
        totals=(30.0, 20.0, 10.0),
    )
    resp["columns"] = {"columnIds": ["2", "1", "0"]}
    values, _ = parse_instances(resp, col, DAYS)
    assert [v.value for v in values] == [9.0, 18.0, 27.0]


@pytest.mark.parametrize(
    "resp",
    [
        _instances([], totals=(1.0, 2.0)),
        {"summaryData": {"totals": "555"}, "rows": []},
        _instances([{"itemId": "No value", "value": "No value", "data": "222"}]),
        _instances([]) | {"columns": {"columnIds": ["0", "1", "1"]}},
        {"rows": []},
        _instances([{"itemId": "No value", "value": "No value", "data": [1.0]}]),
        _instances([{"itemId": "No value", "value": "No value", "data": [101.0, 0.0, 0.0]}]),
        _instances([], totals=(1.0, float("nan"), 2.0)),
    ],
)
def test_a_dimension_report_of_the_wrong_shape_is_malformed(resp):
    col = Column("variables/page", "metrics/occurrences", "variables/page")
    with pytest.raises(MalformedResponse):
        parse_instances(resp, col, DAYS)


def test_trend_body_global_filter_appended():
    b = trend_body("rs", RANGE, [Column("metrics/a", "metrics/a")], "s123", False)
    assert b["globalFilters"][-1] == {"type": "segment", "segmentId": "s123"}
    assert b["settings"]["includeAnomalyDetection"] is False


def test_top_items_body():
    b = top_items_body("dv_x", RANGE, "variables/page", "metrics/occurrences", "s1")
    assert b["dataId"] == "dv_x"
    assert b["dimension"] == "variables/page"
    # "No value" is an item of its own, whatever the data view's own setting for it.
    assert b["settings"] == {
        "countRepeatInstances": True,
        "limit": 100,
        "page": 0,
        "nonesBehavior": "return-nones",
    }
    m = b["metricContainer"]["metrics"][0]
    assert m["id"] == "metrics/occurrences" and m["sort"] == "desc"
    assert b["globalFilters"][-1] == {"type": "segment", "segmentId": "s1"}


def test_breakdown_body_item_ids():
    b = breakdown_body(
        "dv_x",
        "r",
        "variables/page",
        "metrics/occurrences",
        "variables/browsertype",
        ["8", "2", "6", "7", "1"],
        None,
    )
    mc = b["metricContainer"]
    assert [f["itemId"] for f in mc["metricFilters"]] == ["8", "2", "6", "7", "1"]
    assert all(
        f["type"] == "breakdown" and f["dimension"] == "variables/browsertype"
        for f in mc["metricFilters"]
    )
    assert [m["sort"] for m in mc["metrics"] if "sort" in m] == ["desc"]
    assert "sort" in mc["metrics"][0]
    assert [m["filters"] for m in mc["metrics"]] == [[f["id"]] for f in mc["metricFilters"]]
    assert b["settings"]["limit"] == 10
    assert b["dataId"] == "dv_x"


def test_parse_trend_reads_bounds():
    cols = [Column(f"metrics/m{i}", f"metrics/m{i}") for i in range(3)]
    vals, errs = parse_trend(load("trend_anomaly.json"), cols)
    assert errs == []
    assert len(vals) == 92 * 3
    c0 = [v for v in vals if v.component_id == "metrics/m0"]
    assert len(c0) == 92
    assert c0[0].day == date(2026, 8, 8) and c0[-1].day == date(2026, 11, 7)
    assert c0[0].value == 100.0 and c0[0].expected == 98.5
    assert c0[0].upper == 110.0 and c0[0].lower == 90.0
    assert all(isinstance(v.anomaly, bool) for v in vals)
    assert c0[0].anomaly is True and c0[1].anomaly is False


def test_parse_trend_column_error_gives_no_zeros():
    cols = [Column("metrics/ok", "metrics/ok"), Column("metrics/bad", "metrics/bad")]
    vals, errs = parse_trend(load("trend_206.json"), cols)
    assert not [v for v in vals if v.component_id == cols[1].component_id]
    assert len([v for v in vals if v.component_id == "metrics/ok"]) == 92
    assert len(errs) == 1
    assert errs[0].component_id == "metrics/bad"
    assert errs[0].error_code == "unauthorized_metric"
    assert "access" in errs[0].message


def _row(day, data, expected=None):
    return {
        "value": f"{day:%b} {day.day}, {day.year}",
        "data": data,
        "dataExpected": expected or data,
        "dataUpperBound": [x + 1 for x in data],
        "dataLowerBound": [x - 1 for x in data],
        "dataAnomalyDetected": [False] * len(data),
    }


def test_parse_trend_reads_each_value_by_its_column_id():
    # As CJA answered on 2026-12-15: the refused columns 1 and 2 are not in the data lists, and
    # columnIds names the columns that are.
    cols = [Column(f"metrics/m{i}", f"metrics/m{i}") for i in range(5)]
    resp = {
        "columns": {
            "columnIds": ["0", "3", "4"],
            "columnErrors": [
                {"columnId": "1", "errorCode": "unauthorized_segment", "errorDescription": "x"},
                {"columnId": "2", "errorCode": "unauthorized_segment", "errorDescription": "x"},
            ],
        },
        "rows": [_row(date(2026, 11, 6), [10.0, 30.0, 40.0])],
    }
    vals, errs = parse_trend(resp, cols)
    got = {v.component_id: (v.value, v.expected, v.upper) for v in vals}
    assert got == {
        "metrics/m0": (10.0, 10.0, 11.0),
        "metrics/m3": (30.0, 30.0, 31.0),
        "metrics/m4": (40.0, 40.0, 41.0),
    }
    assert sorted(e.component_id for e in errs) == ["metrics/m1", "metrics/m2"]


def test_parse_trend_names_a_column_that_columnids_leaves_out():
    cols = [Column(f"metrics/m{i}", f"metrics/m{i}") for i in range(3)]
    resp = {
        "columns": {"columnIds": ["0", "x", "7", "0", "2"]},
        "rows": [_row(date(2026, 11, 6), [1.0, 9.0, 9.0, 9.0, 3.0])],
    }
    vals, errs = parse_trend(resp, cols)
    assert {v.component_id: v.value for v in vals} == {"metrics/m0": 1.0, "metrics/m2": 3.0}
    assert [(e.component_id, e.error_code) for e in errs] == [("metrics/m1", "invalid_response")]


def test_parse_trend_without_column_ids_reads_by_place():
    cols = [Column(f"metrics/m{i}", f"metrics/m{i}") for i in range(2)]
    resp = {"columns": {}, "rows": [_row(date(2026, 11, 6), [1.0, 2.0])]}
    vals, _ = parse_trend(resp, cols)
    assert [v.value for v in vals] == [1.0, 2.0]


def test_parse_trend_without_anomaly_fields():
    cols = [Column("metrics/ok", "metrics/ok"), Column("metrics/bad", "metrics/bad")]
    vals, _ = parse_trend(load("trend_206.json"), cols)
    assert all(
        v.expected is None and v.upper is None and v.lower is None and v.anomaly is None
        for v in vals
    )


def test_parse_trend_date_falls_back_to_item_id():
    resp = {
        "columns": {"columnIds": ["0"]},
        "rows": [
            # Adobe counts the month in an itemId from 0: 09 is October and 00 is January.
            {"itemId": "1250928", "value": "garbage", "data": [3.0]},
            {"itemId": "1260008", "value": "garbage", "data": [4.0]},
        ],
    }
    vals, _ = parse_trend(resp, [Column("metrics/a", "metrics/a")])
    assert [v.day for v in vals] == [date(2025, 10, 28), date(2026, 1, 8)]


def test_item_id_fallback_agrees_with_the_dates_adobe_sent():
    """Every row of a saved live answer gives the same day by its itemId as by its text."""
    rows = load("live_trend_anomaly.json")["rows"]
    cols = [Column("metrics/a", "metrics/a")]
    by_text, _ = parse_trend({"rows": rows}, cols)
    by_id, _ = parse_trend({"rows": [{**r, "value": "garbage"} for r in rows]}, cols)
    assert rows and [v.day for v in by_id] == [v.day for v in by_text]


@pytest.mark.parametrize(
    "resp",
    [
        [],
        {"rows": [{"data": [1]}]},
        {"rows": [{"itemId": "x", "value": "garbage", "data": [1]}]},
        {"rows": "text"},
        # A value that is not a number would else reach the database and end the run there.
        {"rows": [{"value": "Aug 8, 2026", "data": [1], "dataExpected": [{"a": 1}]}]},
        {"rows": [{"value": "Aug 8, 2026", "data": [1], "dataUpperBound": ["text"]}]},
        {"columns": {"columnErrors": [{"columnId": "0", "errorCode": {"a": 1}}]}},
        # A refused column without columnIds: the place of each other value is not known.
        {
            "columns": {"columnErrors": [{"columnId": "0", "errorCode": "x"}]},
            "rows": [{"value": "Aug 8, 2026", "data": [1]}],
        },
    ],
)
def test_parse_trend_names_an_answer_of_the_wrong_shape(resp):
    with pytest.raises(MalformedResponse):
        parse_trend(resp, [Column("metrics/a", "metrics/a")])


def test_parse_ranked_and_breakdown_name_an_answer_of_the_wrong_shape():
    with pytest.raises(MalformedResponse):
        parse_ranked({"rows": [{"value": "x", "data": []}]})
    with pytest.raises(MalformedResponse):
        parse_breakdown({"rows": [{"value": "x", "data": ["text"]}]})
    with pytest.raises(MalformedResponse):
        parse_ranked({"rows": [{"value": {"a": 1}, "data": [1]}]})
    with pytest.raises(MalformedResponse):
        parse_breakdown({"rows": [{"value": ["x"], "data": [1]}]})


def test_a_number_where_text_belongs_is_read_as_text():
    assert parse_ranked({"rows": [{"value": 404, "data": [2]}]}) == ([(1, "404", 2.0)], 1)
    vals, errs = parse_trend(
        {
            "columns": {"columnIds": ["1"], "columnErrors": [{"columnId": "0", "errorCode": None}]},
            "rows": [{"value": "Aug 8, 2026", "data": [2], "dataExpected": [None]}],
        },
        [Column("metrics/a", "metrics/a"), Column("metrics/b", "metrics/b")],
    )
    assert (errs[0].error_code, errs[0].message) == ("", "")
    assert (vals[0].component_id, vals[0].value, vals[0].expected) == ("metrics/b", 2.0, None)


def test_parse_ranked():
    rows, total = parse_ranked(load("top_items.json"))
    assert total == 250
    assert rows[0] == (1, "Home Page", 5000.0)
    assert rows[2] == (3, "<img src=x onerror=alert(1)>", 900.0)


def test_parse_breakdown():
    rows, totals = parse_breakdown(load("breakdown_browser.json"))
    assert rows[0] == ("Home Page", [10.0, 20.0, 0.0, 5.0, 1.0])
    assert totals == [14.0, 23.0, 2.0, 6.0, 1.0]


# Responses saved from a live run on Demo Data (dgeo1xxpnwcidluma) on 2026-11-07.
# They hold the extra column metadata the live API returns and the parsers ignore.


def test_live_trend_parses_with_anomaly_fields():
    cols = [
        Column("metrics/event25", "metrics/event25"),
        Column("variables/prop7", "metrics/occurrences", exists_dimension="variables/prop7"),
    ]
    values, errors = parse_trend(load("live_trend_anomaly.json"), cols)
    assert errors == []
    assert len(values) == 2 * 92
    by = {(v.component_id, v.day): v for v in values}
    assert by[("metrics/event25", date(2026, 11, 6))].value == 5136.0
    assert by[("variables/prop7", date(2026, 11, 6))].value == 28177.0
    assert min(v.day for v in values) == date(2026, 8, 8)
    assert max(v.day for v in values) == date(2026, 11, 7)
    assert all(
        v.expected is not None and v.upper is not None and v.lower is not None for v in values
    )


def test_live_top_items_parse():
    rows, total = parse_ranked(load("live_top_items.json"))
    assert len(rows) == 100
    assert rows[0][1] == "home"
    assert total == 1387


def test_live_browser_breakdown_parse():
    rows, totals = parse_breakdown(load("live_breakdown_browser.json"))
    assert len(rows) == 10
    assert all(len(vals) == 5 for _, vals in rows)
    assert totals == [213974.0, 65324.0, 83695.0, 12170.0, 56776.0]


def test_a_row_with_too_few_values_records_an_issue_for_each_missing_column():
    """A day without a value is not dropped in silence. The run records an issue instead."""
    from chd.api.reports import INVALID_RESPONSE

    cols = [Column(f"metrics/m{i}", f"metrics/m{i}") for i in range(3)]
    resp = {
        "rows": [
            {"value": "Aug 8, 2026", "data": [1, 2, 3]},
            {"value": "Aug 9, 2026", "data": [4]},
            {"value": "Aug 10, 2026", "data": [5, 6]},
            {"value": "Aug 11, 2026"},
        ]
    }
    vals, errs = parse_trend(resp, cols)
    by = {(v.component_id, v.day.day): v.value for v in vals}
    assert by == {
        ("metrics/m0", 8): 1.0,
        ("metrics/m1", 8): 2.0,
        ("metrics/m2", 8): 3.0,
        ("metrics/m0", 9): 4.0,
        ("metrics/m0", 10): 5.0,
        ("metrics/m1", 10): 6.0,
    }
    assert [(e.component_id, e.error_code, e.message) for e in errs] == [
        (
            "metrics/m0",
            INVALID_RESPONSE,
            "Adobe sent no value for 1 day of this component, the first on 2026-08-11.",
        ),
        (
            "metrics/m1",
            INVALID_RESPONSE,
            "Adobe sent no value for 2 days of this component, the first on 2026-08-09.",
        ),
        (
            "metrics/m2",
            INVALID_RESPONSE,
            "Adobe sent no value for 3 days of this component, the first on 2026-08-09.",
        ),
    ]


def test_a_refused_column_is_not_also_named_for_its_missing_values():
    cols = [Column("metrics/a", "metrics/a"), Column("metrics/b", "metrics/b")]
    resp = {
        "columns": {
            "columnIds": ["0"],
            "columnErrors": [{"columnId": "1", "errorCode": "unauthorized_metric"}],
        },
        "rows": [{"value": "Aug 8, 2026", "data": [1]}],
    }
    vals, errs = parse_trend(resp, cols)
    assert [(v.component_id, v.value) for v in vals] == [("metrics/a", 1.0)]
    assert [(e.component_id, e.error_code) for e in errs] == [("metrics/b", "unauthorized_metric")]


# A number too large for a float, e.g., 400 digits, and the values that JSON can give for
# NaN and 1e400. None of them is a count.
NOT_FINITE = [10**400, float("nan"), float("inf"), float("-inf"), "1e400", "NaN"]


@pytest.mark.parametrize(
    "bad", NOT_FINITE, ids=["400 digits", "nan", "inf", "-inf", "1e400", "NaN"]
)
def test_a_value_that_is_not_a_finite_number_is_a_malformed_answer(bad):
    with pytest.raises(MalformedResponse):
        parse_ranked({"rows": [{"value": "x", "data": [bad]}]})
    with pytest.raises(MalformedResponse):
        parse_breakdown({"rows": [{"value": "x", "data": [1, bad]}]})
    with pytest.raises(MalformedResponse):
        parse_breakdown({"rows": [], "summaryData": {"totals": [bad]}})


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_a_total_count_that_is_not_a_whole_number_is_a_malformed_answer(bad):
    with pytest.raises(MalformedResponse):
        parse_ranked({"rows": [], "totalElements": bad})


@pytest.mark.parametrize(
    "bad",
    [*NOT_FINITE, None, "text", True],
    ids=["400 digits", "nan", "inf", "-inf", "1e400", "NaN", "null", "text", "true"],
)
def test_a_trend_value_that_is_not_a_number_loses_only_that_day_of_that_column(bad):
    # e.g., null or NaN for a calculated metric on a day without visits. The other columns of
    # the batch and the other days keep their values.
    rows = [
        {"value": "Aug 8, 2026", "data": [bad, 5]},
        {"value": "Aug 9, 2026", "data": [3, 6]},
    ]
    cols = [Column("metrics/a", "metrics/a"), Column("metrics/b", "metrics/b")]
    vals, errs = parse_trend({"rows": rows}, cols)
    assert [(v.component_id, v.day.day, v.value) for v in vals] == [
        ("metrics/b", 8, 5.0),
        ("metrics/a", 9, 3.0),
        ("metrics/b", 9, 6.0),
    ]
    assert [(e.component_id, e.error_code, e.message) for e in errs] == [
        (
            "metrics/a",
            "invalid_response",
            "Adobe sent no value for 1 day of this component, the first on 2026-08-08.",
        )
    ]


def test_json_nan_and_1e400_in_a_trend_lose_only_their_days():
    text = '{"rows": [{"value": "Aug 8, 2026", "data": [NaN, 1e400, 4]}]}'
    cols = [Column(f"metrics/{c}", f"metrics/{c}") for c in "abc"]
    vals, errs = parse_trend(json.loads(text), cols)
    assert [(v.component_id, v.value) for v in vals] == [("metrics/c", 4.0)]
    assert [e.component_id for e in errs] == ["metrics/a", "metrics/b"]


def test_a_trend_without_rows_names_each_column_that_was_not_refused():
    cols = [Column("metrics/a", "metrics/a"), Column("metrics/b", "metrics/b")]
    resp = {"columns": {"columnIds": ["1"], "columnErrors": [{"columnId": "0", "errorCode": "x"}]}}
    vals, errs = parse_trend(resp, cols)
    assert vals == []
    assert [(e.component_id, e.error_code, e.message) for e in errs] == [
        ("metrics/a", "x", ""),
        ("metrics/b", "invalid_response", "Adobe sent no daily values."),
    ]
    assert [e.component_id for e in parse_trend({}, cols)[1]] == ["metrics/a", "metrics/b"]


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), "NaN", "1e400"])
def test_an_expected_value_or_bound_that_is_not_finite_is_stored_as_null(bad):
    """Adobe gave no usable number, so the day has no expected value or bound, as for null."""
    row = {
        "value": "Aug 8, 2026",
        "data": [7],
        "dataExpected": [bad],
        "dataUpperBound": [bad],
        "dataLowerBound": [bad],
    }
    [v], errs = parse_trend({"rows": [row]}, [Column("metrics/a", "metrics/a")])
    assert errs == [] and v.value == 7.0
    assert (v.expected, v.upper, v.lower) == (None, None, None)


def test_a_bound_too_large_for_a_float_is_a_malformed_answer():
    row = {"value": "Aug 8, 2026", "data": [7], "dataExpected": [10**400]}
    with pytest.raises(MalformedResponse):
        parse_trend({"rows": [row]}, [Column("metrics/a", "metrics/a")])
