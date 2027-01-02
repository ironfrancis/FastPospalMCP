"""销售报表门店筛选回归测试，使用合成表单和 HTML。"""

from urllib.parse import parse_qs

import httpx
import pytest

from fastpospal.raw.client import PospalClient
from fastpospal.raw.service import PospalService
from fastpospal.semantic.shops import resolve_shop_id


BEGIN = "2025-01-01 00:00:00"
END = "2025-01-01 23:59:59"
TICKET_TABLE = """
<table><thead><tr><th>操作</th><th>门店</th><th>流水号</th></tr></thead>
<tbody>
  <tr data-id="7"><td></td><td>Example B</td><td>TEST-1</td></tr>
  <tr class="ticketItemRow sn_TEST-1"><td>Item</td><td>1</td></tr>
  <tr class="sn_TEST-1 ticketItemRow"><td>Subtotal</td><td>1</td></tr>
</tbody></table>
"""


@pytest.fixture
def reports(monkeypatch):
    calls = []

    def respond(request):
        calls.append((request.url.path, parse_qs(request.content.decode())))
        body = {"successed": True, "totalRecord": 1}
        if request.url.path == "/Report/LoadTicketsByPage":
            body["contentView"] = TICKET_TABLE
        return httpx.Response(200, json=body)

    with PospalClient("", "", session_file=None) as client:
        client.store_host = "https://example.invalid"
        client.user_id = 20
        monkeypatch.setattr(client, "ensure_login", lambda: None)
        monkeypatch.setattr(client, "get_store_name", lambda: "Example Parent")
        client._client.close()
        client._client = httpx.Client(transport=httpx.MockTransport(respond))
        yield PospalService(client), calls


@pytest.mark.parametrize("target", [None, 21, 22])
def test_sales_detail_filters_both_requests_and_labels_only_login_store(reports, target):
    service, calls = reports
    result = service.product_sale_summary(
        begin_datetime=BEGIN, end_datetime=END, user_id=target
    )
    assert [path for path, _ in calls] == [
        "/Report/LoadProductSaleDetailsSummary",
        "/Report/LoadProductSaleDetailsByPage",
    ]
    for _, form in calls:
        assert form["userIds[]"] == [str(target or 20)]
        assert "userId" not in form and "userIds" not in form
    assert result["store_name"] == ("Example Parent" if target is None else None)


@pytest.mark.parametrize("method", ["business_summary", "recharge_summary", "list_recharge_logs"])
def test_other_report_labels_do_not_use_parent_name(reports, method):
    service, _ = reports
    result = getattr(service, method)(begin_datetime=BEGIN, end_datetime=END, user_id=22)
    assert result["store_name"] is None


def test_ticket_filter_repeats_array_key_and_excludes_detail_rows(reports):
    service, calls = reports
    result = service.list_tickets(begin_time=BEGIN, end_time=END, user_ids=[21, 22])
    assert [path for path, _ in calls] == [
        "/Report/LoadTicketSummary",
        "/Report/LoadTicketsByPage",
    ]
    for _, form in calls:
        assert form["userIds[]"] == ["21", "22"]
        assert "userIds" not in form
    assert result["tickets"] == [
        {"ticketId": "7", "门店": "Example B", "流水号": "TEST-1"}
    ]


def test_tickets_resolve_default_after_login(reports, monkeypatch):
    service, calls = reports
    client = service.client
    client.user_id = None
    monkeypatch.setattr(client, "ensure_login", lambda: setattr(client, "user_id", 20))
    service.list_tickets(begin_time=BEGIN, end_time=END)
    assert [form["userIds[]"] for _, form in calls] == [["20"], ["20"]]


def test_missing_login_id_never_sends_an_unscoped_report(reports):
    service, calls = reports
    service.client.user_id = None
    with pytest.raises(RuntimeError, match="userId"):
        service.list_tickets(begin_time=BEGIN, end_time=END)
    assert not calls


def test_empty_selection_never_queries_another_store(reports):
    service, calls = reports
    with pytest.raises(ValueError):
        service.list_tickets(begin_time=BEGIN, end_time=END, user_ids=[])
    with pytest.raises(ValueError):
        service.product_sale_summary(begin_datetime=BEGIN, end_datetime=END, user_id=0)
    assert not calls


def test_single_shop_lookup_rejects_ambiguous_and_unknown_names(monkeypatch):
    monkeypatch.setenv("POSPAL_SHOP_NAME_TO_ID", '{"Example A":"21","Example B":"22"}')
    assert resolve_shop_id(" Example B ") == 22
    with pytest.raises(ValueError):
        resolve_shop_id("Example A,Example B")
    with pytest.raises(ValueError):
        resolve_shop_id("Unknown")


@pytest.mark.parametrize("bad", [0, -1])
def test_invalid_shop_never_falls_back_to_login(reports, monkeypatch, bad):
    service, calls = reports
    monkeypatch.setenv("POSPAL_SHOP_NAME_TO_ID", '{"A": "%s"}' % bad)
    with pytest.raises(ValueError, match="POSPAL_SHOP_NAME_TO_ID"):
        resolve_shop_id("A")
    for query in (service.business_summary, service.list_product_sale_by_page,
                  service.recharge_summary, service.list_recharge_logs):
        with pytest.raises(ValueError):
            query(begin_datetime=BEGIN, end_datetime=END, user_id=bad)
    assert not calls


def test_nested_item_table_is_not_a_receipt():
    from fastpospal.raw.parsers import parse_ticket_rows

    nested = """<table><thead><tr><th>商品</th></tr></thead>
    <tbody><tr><td>Example</td><td>1</td></tr></tbody></table>"""
    assert parse_ticket_rows(TICKET_TABLE.replace(">Item<", ">" + nested + "<")) == [
        {"ticketId": "7", "门店": "Example B", "流水号": "TEST-1"}
    ]
