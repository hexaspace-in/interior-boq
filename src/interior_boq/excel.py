"""Export a BOQ snapshot without making Excel support a core dependency."""

from decimal import Decimal
from io import BytesIO
from typing import List, Optional

from .boq import Choices, amounts, counted, is_supplier_line, totals


_MAX_CELL_TEXT_LENGTH = 32_767


def to_xlsx(lines: List[dict], choices: Optional[Choices] = None) -> bytes:
    """Return XLSX bytes with a room-grouped schedule and a summary from totals()."""
    try:
        from openpyxl import Workbook
    except ModuleNotFoundError as exc:
        if exc.name != "openpyxl":
            raise
        raise ImportError("Excel export requires openpyxl. Run pip install interior-boq[excel].") from exc

    figures = totals(lines, choices=choices)
    selected = {id(line) for line in counted(lines, choices)}
    rooms = {}
    for line in lines:
        rooms.setdefault(line.get("room") or "Whole home", []).append(line)

    rows = [
        ("title", ["Bill of quantities"]),
        ("note", ["Rates and amounts include GST. Subtotals include selected supplier lines only."]),
        ("header", ["Line ID", "Item", "Category", "Unit", "Quantity", "Rate (INR)", "Amount (INR)",
                    "Option group", "Option", "Treatment"]),
    ]
    for room, room_lines in rooms.items():
        rows.append(("group", ["Room", room]))
        for line in room_lines:
            if line.get("status", "ok") != "ok":
                treatment = "Pending approval"
            elif id(line) not in selected:
                treatment = "Unselected option"
            else:
                treatment = "Supplier" if is_supplier_line(line) else "Client estimate"

            rows.append(("line", [
                str(line["id"]), line.get("name") or "", line.get("category") or "other",
                line.get("unit") or "", float(line.get("qty") or 0), float(line.get("rate") or 0),
                amounts(line)["amount"], line.get("option_group") or "", line.get("option_label") or "",
                treatment,
            ]))
        rows.append(("subtotal", [
            None, "Room subtotal", None, None, None, None, float(figures["by_room"].get(room, 0)),
        ]))

    rows.extend([("space", []), ("header", ["Category", "Supplier subtotal (INR)"])])
    rows.extend(("detail", [category, float(amount)]) for category, amount in figures["by_category"].items())

    workbook = Workbook()
    schedule = workbook.active
    schedule.title = "Lines"
    _write_sheet(schedule, rows, [14, 44, 18, 11, 12, 23, 16, 22, 11, 21], "C4")

    summary_rows = [
        ("title", ["BOQ summary"]),
        ("note", ["The supplier total rounds once. Room and category subtotals round as each line is added."]),
        ("header", ["Metric", "Value"]),
        ("subtotal", ["Supplier total (incl. GST)", float(figures["amount"])]),
        ("detail", ["Supplier taxable value", figures["taxable"]]),
        ("detail", ["Supplier GST", figures["gst"]]),
        ("detail", ["Supplier lines", figures["lines"]]),
        ("detail", ["Supplier area (sq ft)", figures["area_sqft"]]),
        ("detail", ["Supplier area (sq m)", figures["area_sqm"]]),
        ("detail", ["Client estimate (incl. GST)", float(figures["client_amount"])]),
        ("detail", ["Client lines", figures["client_lines"]]),
        ("detail", ["Pending amount (incl. GST)", figures["pending_amount"]]),
        ("detail", ["Pending lines", figures["pending_lines"]]),
        ("detail", ["Option groups", figures["option_groups"]]),
        ("detail", ["Open choices", figures["options_open"]]),
    ]
    _write_sheet(workbook.create_sheet("Summary"), summary_rows, [39, 28], "A4")
    with BytesIO() as output:
        workbook.save(output)
        return output.getvalue()


def _rate_number_format(value):
    rate = Decimal(str(value))
    places = max(2, -rate.as_tuple().exponent)
    if max(1, rate.adjusted() + 1) + places > 15:
        return "0.##############E+00"
    return "#,##0.00" + "#" * (places - 2)


def _write_sheet(sheet, rows, widths, freeze_panes):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    styles = {
        "title": ("143545", "FFFFFF"),
        "header": ("20576C", "FFFFFF"),
        "group": ("DAEDF4", "143545"),
        "subtotal": ("E8F2F4", "143545"),
    }
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = freeze_panes
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width

    for index, (kind, values) in enumerate(rows, 1):
        for column, value in enumerate(values, 1):
            if isinstance(value, str) and len(value) > _MAX_CELL_TEXT_LENGTH:
                location = f"{sheet.title}!{get_column_letter(column)}{index}"
                raise ValueError(
                    f"{location} exceeds Excel's {_MAX_CELL_TEXT_LENGTH:,}-character "
                    f"text limit ({len(value):,} characters)."
                )
            cell = sheet.cell(index, column, value)
            if isinstance(value, str):
                # Excel must treat imported descriptions and IDs as text, even if they look like formulas.
                cell.data_type = "s"
            elif isinstance(value, float):
                if kind == "line" and column == 5:
                    cell.number_format = "#,##0.00####"
                elif kind == "line" and column == 6:
                    cell.number_format = _rate_number_format(value)
                else:
                    cell.number_format = "#,##0.00"

        if kind in styles:
            background, foreground = styles[kind]
            fill = PatternFill("solid", fgColor=background)
            font = Font(color=foreground, bold=True, size=15 if kind == "title" else 11)
            for cell in sheet[index]:
                cell.fill = fill
                cell.font = font
        if kind in {"title", "note"}:
            sheet.merge_cells(start_row=index, start_column=1, end_row=index, end_column=len(widths))
            sheet.row_dimensions[index].height = 28 if kind == "title" else 30
            sheet.cell(index, 1).alignment = Alignment(vertical="center", wrap_text=True)
        elif kind == "line":
            sheet.cell(index, 2).alignment = Alignment(vertical="center", wrap_text=True)
