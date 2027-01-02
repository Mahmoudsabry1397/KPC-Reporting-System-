"""Editable Wells Performance Overview workbook with formula-driven charts."""
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.chart import BarChart, PieChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.utils import get_column_letter


def build_performance_workbook(rows, period_hours, path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Wells Performance"
    ws["A1"] = "Wells Performance Overview"
    ws["A1"].font = Font(name="Calibri", size=16, bold=True, color="1F5F7F")
    ws["A2"] = "Reporting period (hours)"
    ws["B2"] = float(period_hours)
    ws["B2"].number_format = "0.0"
    ws["A3"] = ("Edit the blue input cells in this table. Downtime / uptime hours and all charts "
                "recalculate from the edited Downtime % and Well Type values.")
    ws["A3"].font = Font(italic=True, color="666666", size=9)
    headers = ["Well Name", "Well Type", "Downtime %", "Oil Rate (bbl/d)",
               "Gas Rate (MMSCF/d)", "Water Cut %", "Operating Point", "Test Date",
               "Downtime (h)", "Uptime (h)"]
    header_row = 5
    for col, value in enumerate(headers, 1):
        c = ws.cell(header_row, col, value)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F5F7F")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for i, r in enumerate(rows, header_row + 1):
        vals = [r.get("well"), r.get("lift"), float(r.get("down_pct", 0))/100,
                _number(r.get("oil")), _number(r.get("gas")), _number(r.get("bsw")),
                r.get("op_point"), r.get("test_date")]
        for j, value in enumerate(vals, 1):
            c = ws.cell(i, j, value)
            c.font = Font(color="0070C0")
            if j == 3:
                c.number_format = "0.0%"
            if j in (4, 5, 6):
                c.number_format = "0.0"
        ws.cell(i, 9, f"=C{i}*$B$2")
        ws.cell(i, 10, f"=$B$2-I{i}")
        ws.cell(i, 9).number_format = ws.cell(i, 10).number_format = "0.00"
    last = header_row + len(rows)
    if rows:
        tab = Table(displayName="PerformanceOverview", ref=f"A{header_row}:J{last}")
        tab.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True,
                                            showColumnStripes=False)
        ws.add_table(tab)
    ws.freeze_panes = "A6"
    ws.auto_filter.ref = f"A{header_row}:J{last}"
    widths = [20, 13, 13, 16, 19, 14, 20, 14, 15, 13]
    for col, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.row_dimensions[header_row].height = 32

    charts = wb.create_sheet("Charts")
    charts["A1"] = "Uptime / Downtime Charts"
    charts["A1"].font = Font(size=16, bold=True, color="1F5F7F")
    charts["A3"], charts["B3"], charts["C3"] = "Lift Type", "Uptime (h)", "Downtime (h)"
    lifts = ["ESP", "RRL", "NF"]
    for idx, lift in enumerate(lifts, 4):
        charts.cell(idx, 1, lift)
        charts.cell(idx, 2, f'=SUMIF(\'Wells Performance\'!$B$6:$B$200,A{idx},\'Wells Performance\'!$J$6:$J$200)')
        charts.cell(idx, 3, f'=SUMIF(\'Wells Performance\'!$B$6:$B$200,A{idx},\'Wells Performance\'!$I$6:$I$200)')
    bar = BarChart()
    bar.type = "col"
    bar.style = 10
    bar.title = "Uptime vs Downtime by Lift Type"
    bar.y_axis.title = "Hours"
    bar.x_axis.title = "Lift Type"
    bar.add_data(Reference(charts, min_col=2, max_col=3, min_row=3, max_row=6), titles_from_data=True)
    bar.set_categories(Reference(charts, min_col=1, min_row=4, max_row=6))
    bar.height, bar.width = 8, 16
    charts.add_chart(bar, "A9")

    for i, lift in enumerate(lifts):
        row = 4 + i
        pie = PieChart()
        pie.title = f"{lift} Uptime / Downtime"
        pie.add_data(Reference(charts, min_col=2, max_col=3, min_row=row, max_row=row), from_rows=True, titles_from_data=False)
        pie.set_categories(Reference(charts, min_col=2, max_col=3, min_row=3, max_row=3))
        pie.dataLabels = DataLabelList()
        pie.dataLabels.showPercent = True
        pie.height, pie.width = 7, 9
        charts.add_chart(pie, f"R{1 + i*15}")
    charts.column_dimensions["A"].width = 18
    charts.column_dimensions["B"].width = 18
    charts.column_dimensions["C"].width = 18
    wb.calculation.fullCalcOnLoad = True
    wb.calculation.forceFullCalc = True
    wb.calculation.calcMode = "auto"
    wb.save(path)


def _number(value):
    try:
        if value in (None, "", "-"):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None
