"""Word report builder (python-docx)."""
import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.image as mpimg
from matplotlib.patches import FancyBboxPatch, Rectangle
from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

NAVY = RGBColor(0x1F, 0x5F, 0x7F)
GREY = RGBColor(0x59, 0x59, 0x59)
PAGE_W, PAGE_H = 27.94, 21.59  # US Letter landscape (cm), same as the existing report


# ------------------------------------------------------------------ cover
def make_cover(assets, title, period, prepared_by, path):
    """Branded cover inspired by the supplied Weatherford / Khalda / ForeSite reference."""
    fig = plt.figure(figsize=(11, 8.5), facecolor="#F5F7F8")
    ax = fig.add_axes([0, 0, 1, 1])
    bg = os.path.join(assets, "cover_bg.png")
    if os.path.exists(bg):
        ax.imshow(mpimg.imread(bg), aspect="auto", extent=[0, 1, 0, 1], alpha=0.34)
    ax.set_xlim(0, 1); ax.set_ylim(0, 1); ax.axis("off")
    ax.add_patch(Rectangle((0, 0), 1, 1, color="#FFFFFF", alpha=0.48, lw=0))
    ax.add_patch(Rectangle((0, 0.975), 1, 0.025, color="#1F5F7F", lw=0))
    ax.add_patch(Rectangle((0, 0), 1, 0.012, color="#B51F32", lw=0))

    def logo(name, x, y, width, height):
        p = os.path.join(assets, name)
        if os.path.exists(p):
            a = fig.add_axes([x, y, width, height])
            a.imshow(mpimg.imread(p)); a.axis("off")

    logo("logo_weatherford.png", 0.035, 0.865, 0.19, 0.105)
    logo("logo_khalda.png", 0.795, 0.855, 0.17, 0.115)
    # Central ForeSite identity on a restrained white panel.
    ax.add_patch(FancyBboxPatch((0.365, 0.675), 0.27, 0.105,
                                boxstyle="round,pad=0.008,rounding_size=0.012",
                                fc="white", ec="#B7C8D2", lw=1.2, alpha=0.97))
    logo("logo_foresite.png", 0.385, 0.685, 0.23, 0.085)
    ax.text(0.5, 0.595, title or "Weekly Report", ha="center", va="center",
            fontsize=29, fontweight="bold", color="#A71930")
    ax.text(0.5, 0.535, "PRODUCTION OPTIMIZATION PLATFORM", ha="center", va="center",
            fontsize=9.5, color="#405B6B", fontweight="bold")

    # Three linked report sections, echoing the reference cover's navigation ribbon.
    labels = ["Wells Summary", "Downtime Analysis", "Recommended Actions"]
    xs = [0.17, 0.405, 0.64]
    colors = ["#17617F", "#287FA4", "#7D91A0"]
    for x, label, color in zip(xs, labels, colors):
        ax.add_patch(plt.Polygon([[x, 0.355], [x+0.045, 0.405], [x+0.19, 0.405],
                                  [x+0.225, 0.355], [x+0.19, 0.305], [x+0.045, 0.305]],
                                 closed=True, facecolor=color, edgecolor="white", lw=1.2, alpha=0.97))
        ax.add_patch(FancyBboxPatch((x+0.055, 0.31), 0.155, 0.09,
                                    boxstyle="round,pad=0.006,rounding_size=0.012",
                                    fc="#FFFFFF", ec=color, lw=1.0, alpha=0.98))
        ax.text(x+0.132, 0.355, label, ha="center", va="center",
                fontsize=10, fontweight="bold", color="#193247", wrap=True)

    ax.text(0.5, 0.225, period, ha="center", va="center", fontsize=14,
            fontweight="bold", color="#263746")
    ax.add_patch(FancyBboxPatch((0.285, 0.105), 0.43, 0.075,
                                boxstyle="round,pad=0.008,rounding_size=0.012",
                                fc="#17617F", ec="#0D4B66", lw=1.0, alpha=0.98))
    ax.text(0.5, 0.143, f"PREPARED BY  |  {prepared_by}", ha="center", va="center",
            fontsize=8.2, fontweight="bold", color="white")
    ax.text(0.5, 0.055, "WEEKLY WELL SURVEILLANCE & PRODUCTION REPORT",
            ha="center", va="center", fontsize=8.5, color="#5D6F7B", fontweight="bold")
    fig.savefig(path, dpi=180, facecolor=fig.get_facecolor())
    plt.close(fig)


# ------------------------------------------------------------------ docx helpers
def _shade(cell, hexcolor):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hexcolor)
    tcPr.append(shd)


def _repeat_header(row):
    trPr = row._tr.get_or_add_trPr()
    el = OxmlElement("w:tblHeader")
    el.set(qn("w:val"), "true")
    trPr.append(el)


def _no_split(row):
    trPr = row._tr.get_or_add_trPr()
    el = OxmlElement("w:cantSplit")
    el.set(qn("w:val"), "true")
    trPr.append(el)


def _field(paragraph, code):
    r = paragraph.add_run()
    for t, txt in (("begin", None), (None, code), ("end", None)):
        if t:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), t)
        else:
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = txt
        r._r.append(el)
    return r


def _cell(cell, text, bold=False, size=9, color=None, align=None):
    cell.text = ""
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.space_before = Pt(0)
    if align:
        p.alignment = align
    run = p.add_run(str(text))
    run.bold = bold
    run.font.size = Pt(size)
    if color is not None:
        run.font.color.rgb = color


def _table(doc, headers, widths, rows, size=9, shade_rows=None, align_center=()):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    for i, wd in enumerate(widths):
        t.columns[i].width = Cm(wd)
    for i, h in enumerate(headers):
        c = t.rows[0].cells[i]
        c.width = Cm(widths[i])
        _cell(c, h, bold=True, size=size, color=RGBColor(255, 255, 255))
        _shade(c, "1F5F7F")
    _repeat_header(t.rows[0])
    for ri, row in enumerate(rows):
        cells = t.add_row().cells
        _no_split(t.rows[-1])
        for i, v in enumerate(row):
            cells[i].width = Cm(widths[i])
            _cell(cells[i], v, size=size, align=WD_ALIGN_PARAGRAPH.CENTER if i in align_center else None)
            fill = (shade_rows or {}).get(ri)
            if fill:
                _shade(cells[i], fill)
    return t


def _heading(doc, text, size=15, page_break=False, space_before=6):
    p = doc.add_paragraph()
    p.paragraph_format.page_break_before = page_break
    p.paragraph_format.space_before = Pt(space_before)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.keep_with_next = True
    r = p.add_run(text)
    r.bold = True
    r.font.size = Pt(size)
    r.font.color.rgb = NAVY
    pPr = p._p.get_or_add_pPr()
    bd = OxmlElement("w:pBdr")
    b = OxmlElement("w:bottom")
    for k, v in (("val", "single"), ("sz", "8"), ("space", "1"), ("color", "1F5F7F")):
        b.set(qn(f"w:{k}"), v)
    bd.append(b)
    pPr.append(bd)
    return p


def _bullet(doc, text, size=10, italic=False, color=None):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(1)
    p.paragraph_format.space_before = Pt(0)
    r = p.add_run(text)
    r.font.size = Pt(size)
    r.italic = italic
    if color is not None:
        r.font.color.rgb = color
    return p


def _para(doc, text, size=10, bold=False, italic=False, color=None, after=2):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(after)
    p.paragraph_format.space_before = Pt(0)
    r = p.add_run(text)
    r.font.size = Pt(size)
    r.bold, r.italic = bold, italic
    if color is not None:
        r.font.color.rgb = color
    return p


def _kv_table(doc, rows, widths, size=8.5):
    t = doc.add_table(rows=0, cols=4)
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    for i, wd in enumerate(widths):
        t.columns[i].width = Cm(wd)
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].width = Cm(widths[i])
            _cell(cells[i], v, bold=(i in (0, 2)), size=size)
            if i in (0, 2):
                _shade(cells[i], "EEF3F6")
    return t


def _fit_cm(path, max_w, max_h):
    from PIL import Image
    with Image.open(path) as im:
        w, h = im.size
    ratio = h / w if w else 0.6
    width = min(max_w, max_h / ratio)
    return width, width * ratio



def _embed_excel_workbook(docx_path, workbook_path):
    """Embed the generated XLSX as an Excel OLE object in the Word package."""
    import os
    import re
    import zipfile
    from lxml import etree

    if not workbook_path or not os.path.isfile(workbook_path):
        raise FileNotFoundError("Editable performance workbook was not created.")

    ns = {
        "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
        "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
        "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
    }
    with zipfile.ZipFile(docx_path, "r") as zin:
        parts = {name: zin.read(name) for name in zin.namelist()}

    doc = etree.fromstring(parts["word/document.xml"])
    rels = etree.fromstring(parts["word/_rels/document.xml.rels"])
    types = etree.fromstring(parts["[Content_Types].xml"])

    # Find the exact overview heading and insert the embedded workbook immediately below it.
    heading = None
    for p in doc.xpath(".//w:p", namespaces=ns):
        if "".join(p.xpath(".//w:t/text()", namespaces=ns)).strip() == "Wells Performance Overview":
            heading = p
            break
    if heading is None:
        raise RuntimeError("Wells Performance Overview heading was not found in the Word report.")

    used = []
    for rel in rels:
        m = re.fullmatch(r"rId(\d+)", rel.get("Id", ""))
        if m:
            used.append(int(m.group(1)))
    rid = "rId" + str(max(used or [0]) + 1)
    rel = etree.SubElement(rels, "{%s}Relationship" % ns["rel"])
    rel.set("Id", rid)
    rel.set("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/oleObject")
    rel.set("Target", "embeddings/EditableWellsPerformance.xlsx")

    # Register the embedded XLSX package content type.
    if not types.xpath("./ct:Default[@Extension='xlsx']", namespaces=ns):
        default = etree.SubElement(types, "{%s}Default" % ns["ct"])
        default.set("Extension", "xlsx")
        default.set("ContentType", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    p = etree.Element("{%s}p" % ns["w"])
    ppr = etree.SubElement(p, "{%s}pPr" % ns["w"])
    jc = etree.SubElement(ppr, "{%s}jc" % ns["w"])
    jc.set("{%s}val" % ns["w"], "center")
    run = etree.SubElement(p, "{%s}r" % ns["w"])
    obj = etree.SubElement(run, "{%s}object" % ns["w"])
    obj.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}dxaOrig", "2400")
    obj.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}dyaOrig", "1200")
    shape = etree.SubElement(obj, "{urn:schemas-microsoft-com:vml}shape")
    shape.set("id", "_x0000_i1025")
    shape.set("type", "#_x0000_t75")
    shape.set("style", "width:180pt;height:90pt")
    shape.set("o:ole", "")
    imagedata = etree.SubElement(shape, "{urn:schemas-microsoft-com:office:office}OLEObject")
    imagedata.set("Type", "Embed")
    imagedata.set("ProgID", "Excel.Sheet.12")
    imagedata.set("ShapeID", "_x0000_i1025")
    imagedata.set("DrawAspect", "Icon")
    imagedata.set("ObjectID", "_192837465")
    imagedata.set("{%s}id" % ns["r"], rid)
    anchor = heading
    anchor.addnext(p)

    parts["word/document.xml"] = etree.tostring(doc, xml_declaration=True, encoding="UTF-8", standalone=True)
    parts["word/_rels/document.xml.rels"] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8", standalone=True)
    parts["[Content_Types].xml"] = etree.tostring(types, xml_declaration=True, encoding="UTF-8", standalone=True)
    with zipfile.ZipFile(docx_path, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data in parts.items():
            zout.writestr(name, data)
        zout.write(workbook_path, "word/embeddings/EditableWellsPerformance.xlsx")
\n\n# ------------------------------------------------------------------ main builder
def build_report(ctx, out_path, embedded_workbook_path=None):
    """ctx keys: title, period, prepared_by, assets, tmp, rows(list of well dicts), counts, charts, events,
    recs, exceptions"""
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "Calibri"
    st.font.size = Pt(10)
    # cover section
    s0 = doc.sections[0]
    s0.orientation = WD_ORIENT.LANDSCAPE
    s0.page_width, s0.page_height = Cm(PAGE_W), Cm(PAGE_H)
    s0.left_margin = s0.right_margin = s0.top_margin = s0.bottom_margin = Cm(0)
    cover_png = os.path.join(ctx["tmp"], "cover.png")
    make_cover(ctx["assets"], ctx["title"], ctx["period"], ctx["prepared_by"], cover_png)
    cp = doc.paragraphs[0] if doc.paragraphs else doc.add_paragraph()
    cp.paragraph_format.space_after = Pt(0)
    cp.add_run().add_picture(cover_png, width=Cm(PAGE_W), height=Cm(PAGE_H - 0.45))
    # content section
    s1 = doc.add_section(WD_SECTION.NEW_PAGE)
    s1.orientation = WD_ORIENT.LANDSCAPE
    s1.page_width, s1.page_height = Cm(PAGE_W), Cm(PAGE_H)
    s1.left_margin = s1.right_margin = Cm(1.27)
    s1.top_margin, s1.bottom_margin = Cm(1.0), Cm(1.3)
    s1.footer.is_linked_to_previous = False
    fp = s1.footer.paragraphs[0]
    fp.text = ""
    wlogo = os.path.join(ctx["assets"], "logo_weatherford.png")
    if os.path.exists(wlogo):
        fp.add_run().add_picture(wlogo, height=Cm(0.8))
    fstyle = doc.styles["Footer"].element.get_or_add_pPr()
    for tabs in fstyle.findall(qn("w:tabs")):
        fstyle.remove(tabs)
    fp.paragraph_format.tab_stops.add_tab_stop(Cm(25.4), WD_TAB_ALIGNMENT.RIGHT)
    fp.add_run("\t")
    rr = fp.add_run("Page ")
    rr.font.size = Pt(9)
    _field(fp, "PAGE").font.size = Pt(9)

    rows = ctx["rows"]
    # ---- Wells summary
    _heading(doc, f"Wells Summary  |  {ctx['period']}", 16, space_before=0)
    c = ctx["counts"]
    kt = doc.add_table(rows=1, cols=4)
    kt.alignment = WD_TABLE_ALIGNMENT.CENTER
    kt.autofit = False
    for i, (lab, val) in enumerate([("Total Wells On FS", c["total"]), ("ESP Wells", c["ESP"]),
                                    ("RRL Wells", c["RRL"]), ("Natural Flow Wells", c["NF"])]):
        cell = kt.rows[0].cells[i]
        cell.width = Cm(6.3)
        _shade(cell, "EEF3F6")
        cell.text = ""
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r1 = p.add_run(lab + "\n")
        r1.bold, r1.font.size = True, Pt(10)
        r2 = p.add_run(str(val))
        r2.bold, r2.font.size, r2.font.color.rgb = True, Pt(20), NAVY
    doc.add_paragraph().paragraph_format.space_after = Pt(0)
    pic = doc.add_paragraph()
    pic.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pic.add_run().add_picture(ctx["charts"]["running"], height=Cm(3.6))

    _heading(doc, "Wells Performance Overview", 13)
    hdr = ["Well Name", "Well Type", "Downtime", "Oil Rate bb-d", "Gas Rate MMSCF/D", "Water Cut %",
           "Operating Point", "Test Date"]
    widths = [4.6, 2.2, 2.4, 3.2, 3.6, 2.8, 3.6, 3.0]
    body, shade = [], {}
    for i, w in enumerate(rows):
        stopped = w["down_pct"] >= 99 or w["state_end"] == "Stopped" and w["down_pct"] >= 50
        body.append([w["well"], w["lift"], f"{round(w['down_pct'])}%",
                     "" if stopped else w["oil"], w["status_text"] if stopped else w["gas"],
                     "" if stopped else w["bsw"], "" if stopped else w["op_point"], w["test_date"]])
        if stopped:
            shade[i] = "F8D7D3"
        elif i % 2:
            shade[i] = "F3F7F9"
    _table(doc, hdr, widths, body, size=8.5, shade_rows=shade, align_center=(1, 2, 3, 4, 5, 6, 7))
    _para(doc, "Rates and water cut come from the latest well test on or before the end of the report week "
               "(test date shown). Operating point is taken from the Overrides sheet or the latest chat message.",
          size=8, italic=True, color=GREY)
    if ctx["exceptions"]:
        _heading(doc, "Key Observations", 13)
        for line in ctx["exceptions"]:
            _bullet(doc, line, size=10)

    # ---- Downtime analysis
    _heading(doc, "Downtime Analysis", 16, page_break=True, space_before=0)
    doc.add_paragraph().add_run().add_picture(ctx["charts"]["downtime"], width=Cm(24.5))
    doc.add_paragraph().add_run().add_picture(ctx["charts"]["uptime"], width=Cm(24.5))
    if ctx["charts"].get("lift_pies"):
        _heading(doc, "Uptime / Downtime by Lift Type", 13)
        for lift in ("ESP", "RRL", "NF"):
            pie_path = ctx["charts"]["lift_pies"].get(lift)
            if pie_path:
                doc.add_paragraph().add_run().add_picture(pie_path, width=Cm(8.2))
    _heading(doc, "Downtime Events", 13, page_break=True, space_before=0)
    if ctx["events"]:
        ev_rows = [[e["well"], e["lift"], e["start"], e["end"], f"{e['dur_h']:.2f}", e["note"]] for e in ctx["events"][:80]]
        _table(doc, ["Well", "Type", "Stop", "Restart", "Duration (h)", "Evidence source", "Engineering comment"],
               [3.5, 1.5, 3.0, 3.0, 2.2, 4.2, 7.0],
               [[e["well"], e["lift"], e["start"], e["end"], f'{e["dur_h"]:.2f}', e.get("source", "ForeSite"), e["note"]]
                for e in ctx["events"][:80]], size=8, align_center=(1, 2, 3, 4))
        if len(ctx["events"]) > 80:
            _para(doc, f"{len(ctx['events']) - 80} more events are listed in the check file.", size=8, italic=True, color=GREY)
    else:
        _para(doc, "No confirmed stop/restart events were identified in the WhatsApp TXT export.")
    conflicts = ctx.get("daily_conflicts", [])
    if conflicts:
        _heading(doc, "Daily Summary / ForeSite Reconciliation Required", 12)
        _table(doc, ["Well", "Daily Summary Downtime", "ForeSite Downtime", "Review"],
               [3.5, 3.5, 3.5, 15.0],
               [[x["well"], f"{x['daily_pct']:.1f}%", (f"{x['foresite_pct']:.1f}%" if x.get("foresite_pct") is not None else "Not in export"), x["review"]] for x in conflicts],
               size=8)

    # ---- Data quality and availability
    _heading(doc, "Data Quality & Parameter Availability", 16, page_break=True, space_before=0)
    quality = ctx.get("quality", [])
    if quality:
        # Simple, compact table: one row per affected well.
        grouped = {}
        for q in quality:
            well = str(q.get("well", "")).strip()
            issue = str(q.get("issue", "")).strip()
            if well and issue:
                grouped.setdefault(well, set()).add(issue)
        qrows = [[well, " / ".join(sorted(issues))] for well, issues in sorted(grouped.items())]
        _table(doc, ["Well", "Data Quality Issue"], [7.0, 17.0], qrows, size=9)
    else:
        _para(doc, "No data-quality issues identified in the latest Weekly MD surveillance screenshot.")

    # ---- Recommended actions
    _heading(doc, "Recommended Actions", 16, page_break=True, space_before=0)
    if ctx["recs"]:
        _table(doc, ["Well", "Type", "Date", "Recommended Action"], [4.0, 1.8, 2.6, 17.0],
               [[r["well"], r["lift"], r["date"], r["text"]] for r in ctx["recs"]], size=9, align_center=(1, 2))
    else:
        _para(doc, "No recommendations were available for this reporting period.")

    # ---- Lift-type summary pages (one concise page per artificial / natural lift group)
    summaries = ctx.get("lift_summaries", {})
    for lift, label in (("ESP", "ESP Wells Summary"), ("RRL", "Rod Lift Wells Summary"), ("NF", "Natural Flow Wells Summary")):
        data = summaries.get(lift, {})
        if not data or not data.get("total"):
            continue
        _heading(doc, label, 16, page_break=True, space_before=0)
        cards = doc.add_table(rows=1, cols=4)
        cards.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, (lab, val) in enumerate((("Total wells", data.get("total", 0)),
                                        ("Running at period end", data.get("running", 0)),
                                        ("Stopped at period end", data.get("stopped", 0)),
                                        ("Unknown state", data.get("unknown", 0)))):
            cell = cards.rows[0].cells[i]
            _shade(cell, "EEF3F6")
            cell.text = ""
            para = cell.paragraphs[0]
            para.alignment = WD_ALIGN_PARAGRAPH.CENTER
            rr = para.add_run(f"{lab}\\n"); rr.bold = True; rr.font.size = Pt(9)
            rr = para.add_run(str(val)); rr.bold = True; rr.font.size = Pt(18); rr.font.color.rgb = NAVY
        _para(doc, f"Confirmed downtime recorded: {data.get('downtime_h', 0):.1f} hours across this lift group.",
              size=10, bold=True, color=NAVY)
        lift_rows = []
        for w in rows:
            if w["lift"] == lift:
                lift_rows.append([w["well"], w["state_end"], f"{w['down_pct']:.1f}%",
                                  f"{w.get('down_h', 0):.1f}", f"{w.get('unknown_h', 0):.1f}",
                                  w["oil"] or "-", w["test_date"]])
        _table(doc, ["Well", "End-of-period state", "Downtime", "Downtime (h)", "Unknown (h)", "Oil rate (BOPD)", "Latest test"],
               [5.2, 3.6, 2.3, 2.5, 2.5, 3.7, 3.2], lift_rows, size=8.5, align_center=(1, 2, 3, 4, 5, 6))
        _para(doc, "State and downtime are based on the available surveillance evidence; intervals without valid evidence are not confirmed as operating or stopped.",
              size=8, italic=True, color=GREY)

    # ---- Well pages
    first = True
    for w in rows:
        _heading(doc, f"{w['well']} | {w['lift']}" + (f"   -   {w['status_note']}" if w["status_note"] else ""),
                 15, page_break=True, space_before=0)
        _para(doc, "Production & Performance Analysis", size=11, bold=True, color=NAVY, after=2)
        for t in w["bullets"]:
            _bullet(doc, t, size=10)
        if w["chart"]:
            lab = _para(doc, "Weekly Trends", size=11, bold=True, color=NAVY, after=2)
            lab.paragraph_format.keep_with_next = True
            pp = doc.add_paragraph()
            pp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            pp.add_run().add_picture(w["chart"], width=Cm(19))
        if w.get("dyna"):
            dn = w["dyna"]
            _heading(doc, f"{w['well']} | RRL  -  Dynamometer Card", 14, page_break=True, space_before=0)
            max_h = 13.0 if len(dn["paths"]) == 1 else 6.8
            for pth in dn["paths"]:
                wd, ht = _fit_cm(pth, 23.0, max_h)
                dp = doc.add_paragraph()
                dp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                dp.add_run().add_picture(pth, width=Cm(wd), height=Cm(ht))
            _para(doc, dn["caption"], size=9, italic=True, color=GREY)
        if w.get("pump"):
            pi = w["pump"]
            _heading(doc, f"{w['well']} | ESP  -  Pump Performance & Operating Conditions", 14, page_break=True,
                     space_before=0)
            _kv_table(doc, pi["equip"], [5.2, 7.5, 5.5, 7.2])
            _para(doc, "", size=4, after=0)
            history = w.get("production_history", [])
            _heading(doc, "Production History Trend", 11)
            if w.get("history_chart"):
                hp = doc.add_paragraph()
                hp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                hp.add_run().add_picture(w["history_chart"], width=Cm(17.5))
            if history:
                latest = history[-1]
                previous = history[-2] if len(history) > 1 else None
                def _v(v, unit, digits=0):
                    try:
                        return "-" if v is None or np.isnan(float(v)) else f"{float(v):,.{digits}f} {unit}"
                    except (TypeError, ValueError):
                        return "-"
                narrative = (f"Latest test on {latest['date']:%d-%b-%Y}: oil rate {_v(latest.get('oil'), 'BOPD')}, "
                             f"liquid rate {_v(latest.get('liq'), 'BFPD')}, and water cut {_v(latest.get('bsw'), '%', 1)}.")
                if previous:
                    narrative += " " + latest.get("remark", "")
                else:
                    narrative += " Only one valid historical test is available, so a test-to-test trend cannot yet be established."
                _para(doc, narrative, size=8.5, color=GREY)
            else:
                _para(doc, "No historical well-test records were available for this ESP well.")
            pp2 = doc.add_paragraph()
            pp2.alignment = WD_ALIGN_PARAGRAPH.CENTER
            pp2.add_run().add_picture(pi["chart"], width=Cm(24))
            note = pi["foot"]
            _para(doc, note, size=8, italic=True, color=GREY)
    doc.save(out_path)
    if embedded_workbook_path:
        _embed_excel_workbook(out_path, embedded_workbook_path)
