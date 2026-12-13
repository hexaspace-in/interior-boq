from io import BytesIO
import sys

import pytest

from interior_boq import totals
from interior_boq.excel import to_xlsx


# Fictional rooms and rates. The supplier group subtotals round independently.
LINES = [
    {"id": "0007", "room": "Kitchen", "category": "hardware", "name": "=Fixture brackets",
     "unit": "no", "qty": 2, "rate": 118.25, "cost_rate": 65},
    {"id": "0011", "room": "Study", "category": "hardware", "name": "Shelf supports",
     "qty": 3, "rate": 100.15},
    {"id": "0100", "room": "Kitchen", "category": "carpentry", "name": "Birch fascia",
     "qty": 1, "rate": 60.90, "option_group": "Fascia", "option_label": "A"},
    {"id": "0101", "room": "Kitchen", "category": "carpentry", "name": "Oak fascia",
     "qty": 1, "rate": 118.10, "option_group": "Fascia", "option_label": "B"},
    {"id": "0021", "room": "Entry", "category": "furniture", "name": "Client bench",
     "qty": 1, "rate": 150.45, "scope": "client"},
    {"id": "0022", "room": "Entry", "category": "paint", "name": "Colour sample",
     "qty": 1, "rate": 40.25, "status": "needs_approval"},
]


@pytest.fixture
def load_xlsx():
    return pytest.importorskip("openpyxl").load_workbook


@pytest.mark.parametrize("choices, selected, amount, kitchen, carpentry, options_open", [
    (None, "0100", 598, 297, 61, 1),
    ({"Fascia": "0101"}, "0101", 655, 354, 118, 0),
])
def test_workbook_reconciles_rooms_categories_and_choices(
    load_xlsx, choices, selected, amount, kitchen, carpentry, options_open,
):
    workbook = load_xlsx(BytesIO(to_xlsx(LINES, choices)))
    assert workbook.sheetnames == ["Lines", "Summary"]
    sheet = workbook["Lines"]
    totals_sheet = workbook["Summary"]

    rows = list(sheet.values)
    grouped, room_subtotals = {}, {}
    line_ids = {line["id"] for line in LINES}
    for row in rows[3:]:
        if row[0] == "Room":
            room = row[1]
            grouped[room] = []
        elif row[1] == "Room subtotal":
            room_subtotals[room] = row[6]
        elif row[0] in line_ids:
            grouped[room].append(row)
    assert {room: [row[0] for row in group] for room, group in grouped.items()} == {
        "Kitchen": ["0007", "0100", "0101"], "Study": ["0011"], "Entry": ["0021", "0022"],
    }

    category_start = next(index for index, row in enumerate(rows) if row[:2] == (
        "Category", "Supplier subtotal (INR)",
    ))
    category_subtotals = {row[0]: row[1] for row in rows[category_start + 1:]}
    calculated = totals(LINES, choices=choices)
    assert room_subtotals == {**calculated["by_room"], "Entry": 0}
    assert room_subtotals == {"Kitchen": kitchen, "Study": 300, "Entry": 0}
    assert category_subtotals == calculated["by_category"] == {"hardware": 536, "carpentry": carpentry}
    assert sum(room_subtotals.values()) == (597 if choices is None else 654)

    summary = dict(list(totals_sheet.values)[3:])
    assert summary["Supplier total (incl. GST)"] == calculated["amount"] == amount
    assert summary["Supplier taxable value"] == calculated["taxable"]
    assert summary["Supplier GST"] == calculated["gst"]
    assert summary["Client estimate (incl. GST)"] == calculated["client_amount"] == 150
    assert summary["Pending amount (incl. GST)"] == calculated["pending_amount"] == 40.25
    assert summary["Open choices"] == calculated["options_open"] == options_open

    data = {row[0]: row for group in grouped.values() for row in group}
    assert [key for key in ("0100", "0101") if data[key][-1] == "Supplier"] == [selected]
    assert data["0021"][-1] == "Client estimate"
    assert data["0022"][-1] == "Pending approval"
    assert data["0007"][4:7] == (2, 118.25, 236.5)
    assert sheet["A5"].value == "0007" and sheet["A5"].data_type == "s"
    assert sheet["B5"].value == "=Fixture brackets" and sheet["B5"].data_type == "s"
    assert all(sheet.cell(5, column).data_type == "n" for column in (5, 6, 7))
    assert sheet.freeze_panes == "C4"
    assert sheet.column_dimensions["B"].width >= 30
    workbook.close()


def test_empty_export_has_headers_and_zero_totals(load_xlsx):
    workbook = load_xlsx(BytesIO(to_xlsx([])))
    assert workbook["Lines"]["A3"].value == "Line ID"
    assert all(row[0] != "Room" for row in workbook["Lines"].values)
    summary = dict(list(workbook["Summary"].values)[3:])
    assert summary["Supplier total (incl. GST)"] == summary["Supplier lines"] == 0
    assert summary["Client estimate (incl. GST)"] == summary["Pending amount (incl. GST)"] == 0
    workbook.close()


def test_export_explains_missing_optional_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "openpyxl", None)
    assert totals([])["amount"] == 0
    with pytest.raises(ImportError, match=r"pip install interior-boq\[excel\]"):
        to_xlsx([])


@pytest.mark.parametrize("rate, quantity, displayed_format", [
    (0.125, 1000, "#,##0.00#"),
    (1.25e-13, 10**15, "0.##############E+00"),
])
def test_numeric_rates_display_their_precision(load_xlsx, rate, quantity, displayed_format):
    line = dict(LINES[0], qty=quantity, rate=rate)
    workbook = load_xlsx(BytesIO(to_xlsx([line])))
    rate_cell, amount_cell = workbook["Lines"]["F5"], workbook["Lines"]["G5"]
    assert (rate_cell.value, rate_cell.data_type, rate_cell.number_format) == (
        rate, "n", displayed_format,
    )
    assert (amount_cell.value, amount_cell.data_type, amount_cell.number_format) == (125, "n", "#,##0.00")
    workbook.close()


def test_cell_limit_preserves_distinct_ids_and_full_description(load_xlsx):
    prefix = "0" * 32766
    ids = [prefix + "A", prefix + "B"]
    description = "d" * 32767
    lines = [dict(LINES[0], id=line_id, name=description) for line_id in ids]
    workbook = load_xlsx(BytesIO(to_xlsx(lines)))
    sheet = workbook["Lines"]
    assert [sheet["A5"].value, sheet["A6"].value] == ids
    assert sheet["B5"].value == description
    assert sheet["A5"].data_type == sheet["B5"].data_type == "s"
    workbook.close()


@pytest.mark.usefixtures("load_xlsx")
@pytest.mark.parametrize("field, coordinate", [("id", "A5"), ("name", "B5"), ("room", "B4")])
def test_overlong_cell_text_raises_before_truncation(field, coordinate):
    prefix = "x" * 32767
    lines = [dict(LINES[0], **{field: prefix + "A"}), dict(LINES[0], **{field: prefix + "B"})]
    with pytest.raises(ValueError, match=rf"Lines!{coordinate}.*32,767"):
        to_xlsx(lines)
