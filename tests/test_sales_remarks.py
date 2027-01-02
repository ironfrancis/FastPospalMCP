"""Synthetic receipt and sales detail fixtures."""
import pytest

from fastpospal.raw.parsers import parse_sale_details, parse_ticket_report


TABLE = """<table><thead><tr><th>流水号</th></tr></thead><tbody>
<tr><td>001</td></tr>
<tr class="ticketItemRow sn_001"><td>
<table><tbody><tr><td><span class="ticketRemark">ignore</span></td></tr></tbody></table>
<span class="ticketRemark extra">备注：A &amp; B</span></td></tr>
<tr><td>002</td></tr>
</tbody></table>"""


def test_receipt_note_matches_only_its_parent():
    assert parse_ticket_report(TABLE) == [
        {"流水号": "001", "ticketRemark": "A & B"}, {"流水号": "002"}
    ]


@pytest.mark.parametrize("bad", ["sn_002", "", "sn_001 sn_002"])
def test_mismatched_note_is_rejected(bad):
    with pytest.raises(ValueError, match="备注"):
        parse_ticket_report(TABLE.replace("sn_001", bad))


def test_duplicate_note_is_rejected():
    with pytest.raises(ValueError, match="备注"):
        parse_ticket_report(TABLE.replace("备注：A", '</span><span class="ticketRemark">A'))


def test_item_note_does_not_leak_between_lines():
    html = """<table><thead><tr><th>流水号</th><th data="TicketItemRemark">备注</th></tr></thead>
    <tbody><tr><td>001</td><td>Blue &amp; Green</td></tr>
    <tr><td>001</td><td>-</td></tr></tbody></table>"""
    rows = parse_sale_details(html)
    assert [row["itemRemark"] for row in rows] == ["Blue & Green", ""]
    assert rows[1]["TicketItemRemark"] == "-"
    assert parse_sale_details(html.replace("TicketItemRemark", "Other"))[0]["itemRemark"] == ""
