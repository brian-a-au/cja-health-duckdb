import pytest
from fakes import FakeClient
from fakes import paged as one_page

from chd.api.client import ApiError
from chd.config import ConfigError
from chd.lookup import (
    list_components,
    list_data_views,
    list_segments,
    resolve_component,
    resolve_data_view,
    resolve_segment,
)


def paged(pages):
    """A responder that answers page N with pages[N]."""

    def answer(params):
        n = params["page"]
        return {"content": pages[n], "totalPages": len(pages), "lastPage": n == len(pages) - 1}

    return answer


DATA_VIEWS = [
    [{"id": "dv_b", "name": "beta"}, {"id": "dv_a", "name": "Alpha"}],
    [
        {"id": "dv_c", "name": "Alpha"},
        {"id": "dv_d", "name": "Delta"},
        {"name": "no id"},
    ],
]


def client():
    return FakeClient(
        gets={
            "/data/dataviews": paged(DATA_VIEWS),
            "/filters": paged([[{"id": "s1", "name": "Mobile"}, {"id": "s2", "name": "Paid"}]]),
        }
    )


def test_list_data_views_reads_every_page_and_sorts_by_name():
    c = client()
    assert [s["id"] for s in list_data_views(c)] == ["dv_a", "dv_c", "dv_b", "dv_d"]
    pages = [p["page"] for m, path, p in c.calls]
    assert pages == [0, 1] and all(p["limit"] == 1000 for _, _, p in c.calls)
    assert all(p["expansion"] == "name" for _, _, p in c.calls)


def test_list_segments_asks_for_the_data_view_and_shared_segments():
    c = client()
    assert [s["name"] for s in list_segments(c, "dv_a")] == ["Mobile", "Paid"]
    assert c.calls[0][2]["dataIds"] == "dv_a" and c.calls[0][2]["includeType"] == "all"


def test_empty_answer_is_one_page():
    c = FakeClient(gets={"/data/dataviews": None})
    assert list_data_views(c) == [] and len(c.calls) == 1


def test_resolve_data_view_by_id_or_name():
    assert resolve_data_view(client(), "dv_d") == "dv_d"
    assert resolve_data_view(client(), "  delta ") == "dv_d"


def test_resolve_data_view_ambiguous_and_missing():
    with pytest.raises(ConfigError, match="More than one data view is named 'alpha': dv_a"):
        resolve_data_view(client(), "alpha")
    with pytest.raises(ConfigError, match="No data view has the ID or name 'zzz'.*chd dataviews"):
        resolve_data_view(client(), "zzz")


def test_the_ids_of_a_name_that_is_not_unique_cannot_change_the_terminal():
    twins = [{"id": "rs\x1b[2J", "name": "Twin"}, {"id": "rs\u202ex", "name": "Twin"}]
    with pytest.raises(ConfigError) as e:
        resolve_data_view(client(), "twin", data_views=twins)
    assert "twin': rs?[2J, rs?x." in str(e.value)
    twin_dims = one_page([{"id": "variables/\x1bx", "name": "T"}] * 2)
    c = FakeClient(gets={"/data/dataviews/dv_1/dimensions": twin_dims})
    with pytest.raises(ConfigError) as e:
        resolve_component(c, "dv_1", "dimension", "t")
    assert "variables/?x, variables/?x." in str(e.value)


def test_the_data_view_id_in_a_lookup_error_cannot_change_the_terminal():
    # With --all-data-views, the data view ID comes from Adobe's list of data views.
    with pytest.raises(ConfigError) as e:
        resolve_component(comp_client("rs\x1b[2J1"), "rs\x1b[2J1", "dimension", "nosuch")
    assert str(e.value).startswith("No dimension in data view rs?[2J1 has the ID or name")
    with pytest.raises(ConfigError) as e:
        resolve_segment(client(), "rs\u202ea", "nope")
    assert "Run chd segments --data-view rs?a to list them." in str(e.value)


def test_resolve_segment():
    assert resolve_segment(client(), "dv_a", "paid") == "s2"
    with pytest.raises(ConfigError, match="chd segments --data-view dv_a"):
        resolve_segment(client(), "dv_a", "nope")


@pytest.mark.parametrize("value", ["s300_abc", "s4242_5f1a2B9c"])
def test_resolve_segment_lets_an_id_through_that_the_list_does_not_hold(value):
    # The list may leave out a segment that the credential can still use, so a value with the
    # shape of a segment ID goes through unchanged.
    assert resolve_segment(client(), "dv_a", value) == value


@pytest.mark.parametrize(
    "value", ["s300", "s300_", "x300_abc", "s300_ab-c", " s300_abc", "S300_abc"]
)
def test_resolve_segment_refuses_a_name_or_an_odd_id_that_is_not_listed(value):
    with pytest.raises(ConfigError, match="No segment has the ID or name"):
        resolve_segment(client(), "dv_a", value)


def test_resolve_segment_prefers_a_name_to_the_shape_of_an_id():
    c = FakeClient(gets={"/filters": paged([[{"id": "s9_real", "name": "s1_x"}]])})
    assert resolve_segment(c, "dv_a", "s1_x") == "s9_real"


def comp_client(data_view_id="dv_1"):
    dimensions = [
        {"id": "variables/web.webPageDetails.name", "name": "Page Name"},
        {"id": "variables/page", "name": "Page"},
        {"id": "variables/twin1", "name": "Twin"},
        {"id": "variables/twin2", "name": "twin"},
        {"name": "no id"},
    ]
    metrics = [{"id": "metrics/signups", "name": "Sign Ups", "type": "int"}]
    return FakeClient(
        gets={
            f"/data/dataviews/{data_view_id}/dimensions": one_page(dimensions),
            f"/data/dataviews/{data_view_id}/metrics": one_page(metrics),
        }
    )


@pytest.mark.parametrize(
    ("kind", "value", "found"),
    [
        ("dimension", "variables/web.webPageDetails.name", "variables/web.webPageDetails.name"),
        ("dimension", "web.webPageDetails.name", "variables/web.webPageDetails.name"),
        ("dimension", "WEB.webpagedetails.NAME", "variables/web.webPageDetails.name"),
        ("dimension", " page name ", "variables/web.webPageDetails.name"),
        ("metric", "signups", "metrics/signups"),
        ("metric", "Sign Ups", "metrics/signups"),
    ],
)
def test_resolve_component(kind, value, found):
    from chd.lookup import resolve_component

    c = comp_client()
    r = resolve_component(c, "dv_1", kind, value)
    assert r["id"] == found
    plural = kind + "s"
    assert c.calls[0][1] == f"/data/dataviews/dv_1/{plural}"
    # The lookup needs only the ID, the name and the type, so it asks for no expansion.
    assert c.calls[0][2] == {"includeType": "hidden", "limit": 1000, "page": 0}


def test_resolve_component_errors():
    from chd.lookup import resolve_component

    with pytest.raises(ConfigError, match="More than one dimension is named 'TWIN'"):
        resolve_component(comp_client(), "dv_1", "dimension", "TWIN")
    with pytest.raises(ConfigError, match="No metric in data view dv_1 has the ID or name 'nope'"):
        resolve_component(comp_client(), "dv_1", "metric", "nope")
    with pytest.raises(ConfigError, match="chd check --data-view dv_1 counts the components"):
        resolve_component(comp_client(), "dv_1", "dimension", "nope")


@pytest.mark.parametrize(
    "answer",
    [[{"id": "dv_1"}], {"content": 5}, {"content": {"id": "dv_1"}}, "text", 7],
)
def test_a_list_in_another_form_is_a_plain_error(answer):
    c = FakeClient(gets={"/data/dataviews": answer, "/filters": answer})
    for read, what in (
        (lambda: list_data_views(c), "the list of data views"),
        (lambda: list_segments(c, "dv_1"), "the list of segments"),
    ):
        with pytest.raises(ApiError) as e:
            read()
        assert e.value.error_code == "invalid_response" and what in e.value.message


def test_rows_with_an_id_or_name_of_another_type():
    """A row without a text ID is left out. A name that is not text is shown as empty."""
    rows = [
        {"id": 5, "name": "number id"},
        {"id": "dv_b", "name": 7},
        {"id": "dv_a", "name": "Alpha"},
        {"id": "dv_c", "name": None},
    ]
    c = FakeClient(
        gets={
            # A page count that is not a number ends the list after the first page.
            "/data/dataviews": {
                "content": rows,
                "lastPage": False,
                "totalPages": "3",
            },
            "/filters": {"content": [{"id": 5, "name": "x"}, {"id": "s1", "name": 5}]},
        }
    )
    assert list_data_views(c) == [
        {"id": "dv_b", "name": ""},
        {"id": "dv_c", "name": ""},
        {"id": "dv_a", "name": "Alpha"},
    ]
    assert len(c.calls) == 1
    assert list_segments(c, "dv_1") == [{"id": "s1", "name": ""}]


def test_components_with_an_id_or_name_of_another_type():
    rows = [
        {"id": 5, "name": "number id"},
        "text",
        {"id": "metrics/visits", "name": 7, "type": ["int"]},
        {"id": "metrics/orders", "name": "Orders", "type": "int"},
    ]
    c = FakeClient(
        gets={
            "/data/dataviews/dv_1/metrics": one_page(rows),
            "/data/dataviews/dv_1/dimensions": "text",
        }
    )
    assert list_components(c, "dv_1", "metric") == [
        {"id": "metrics/visits", "name": "metrics/visits", "type": None},
        {"id": "metrics/orders", "name": "Orders", "type": "int"},
    ]
    assert resolve_component(c, "dv_1", "metric", "orders")["id"] == "metrics/orders"
    with pytest.raises(ApiError) as e:
        list_components(c, "dv_1", "dimension")
    assert e.value.error_code == "invalid_response"
    assert "the list of dimensions" in e.value.message


def test_without_last_page_the_page_count_says_whether_more_pages_follow():
    pages = [[{"id": f"dv_{i}", "name": f"n{i}"}] for i in range(3)]

    def answer(params):
        return {"content": pages[params["page"]], "totalPages": 3}

    c = FakeClient(gets={"/data/dataviews": answer})
    assert len(list_data_views(c)) == 3 and len(c.calls) == 3


def test_without_a_page_count_only_a_full_page_can_have_a_next_one():
    full = [{"id": f"dv_{i}", "name": f"n{i}"} for i in range(1000)]
    pages = [full, [{"id": "dv_last", "name": "last"}]]

    def answer(params):
        return {"content": pages[params["page"]], "lastPage": False}

    c = FakeClient(gets={"/data/dataviews": answer})
    assert len(list_data_views(c)) == 1001 and len(c.calls) == 2


def test_an_answer_that_is_a_list_cannot_be_read():
    from chd.api.client import ApiError

    c = FakeClient(gets={"/data/dataviews": []})
    with pytest.raises(ApiError):
        list_data_views(c)
