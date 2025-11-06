import io
from pathlib import Path
from typing import Any, List, Optional, Tuple

from PIL import Image, ImageDraw
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.graphics.barcode import createBarcodeDrawing
from reportlab.graphics import renderPDF
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle,
    Paragraph, Image as RLImage, Spacer
)
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from openpyxl import load_workbook
from openpyxl.styles import Border, Side

from ..utils.helpers import mm_to_pts
from .kiz_assigner import strip_gs_separators, human_readable_kiz


def _register_fonts_for_pdf():
    try:
        here = Path(__file__).parent
    except NameError:
        here = Path.cwd()
    font_path = here.parent / "DejaVuSans.ttf"
    pdfmetrics.registerFont(TTFont("DejaVu", str(font_path)))


def _pil_bytes_to_rlimage(photo_bytes: Optional[bytes], max_w_mm: float, max_h_mm: float) -> RLImage:
    if not photo_bytes:
        img = Image.new("RGB", (200, 200), "white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
    else:
        buf = io.BytesIO(photo_bytes)
        try:
            img = Image.open(buf)
        except Exception:
            img = Image.new("RGB", (200, 200), "white")
        if img.mode != "RGB":
            img = img.convert("RGB")
        max_w_px = 400
        max_h_px = 400
        iw, ih = img.size
        k = min(max_w_px / iw, max_h_px / ih, 1.0)
        img = img.resize((int(iw * k), int(ih * k)))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)

    rl_img = RLImage(buf)
    rl_img._restrictSize(max_w_mm * mm, max_h_mm * mm)
    return rl_img


def build_picking_pdf(
    rows: List[dict],
    out_pdf: Path,
    title_number: str,
    dt_str: str,
):
    _register_fonts_for_pdf()

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        name="NormalDejaVu",
        fontName="DejaVu",
        fontSize=9,
        leading=11,
        textColor=colors.black,
    ))
    styles.add(ParagraphStyle(
        name="HeaderDejaVu",
        fontName="DejaVu",
        fontSize=14,
        leading=16,
        textColor=colors.white,
        spaceAfter=2*mm,
    ))
    styles.add(ParagraphStyle(
        name="PurpleBrand",
        fontName="DejaVu",
        fontSize=14,
        leading=16,
        textColor=colors.HexColor("#7934E9"),
        alignment=2,
    ))
    styles.add(ParagraphStyle(
        name="TableHeader",
        fontName="DejaVu",
        fontSize=8,
        leading=10,
        textColor=colors.black,
        alignment=1,
        bold=True,
    ))
    styles.add(ParagraphStyle(
        name="CellCenter",
        fontName="DejaVu",
        fontSize=8,
        leading=10,
        alignment=1,
    ))
    styles.add(ParagraphStyle(
        name="CellLeft",
        fontName="DejaVu",
        fontSize=8,
        leading=10,
        alignment=0,
    ))

    doc = SimpleDocTemplate(
        str(out_pdf),
        pagesize=A4,
        leftMargin=15*mm,
        rightMargin=15*mm,
        topMargin=15*mm,
        bottomMargin=15*mm,
    )

    flow: List[Any] = []

    header_top_table = Table(
        [
            [
                Paragraph(f"Дата: {dt_str}", styles["NormalDejaVu"]),
                Paragraph("wbpartners", styles["PurpleBrand"]),
            ]
        ],
        colWidths=[100*mm, 70*mm],
    )
    header_top_table.setStyle(TableStyle([
        ("VALIGN", (0,0), (-1,-1), "TOP"),
        ("ALIGN", (0,0), (0,0), "LEFT"),
        ("ALIGN", (1,0), (1,0), "RIGHT"),
    ]))
    flow.append(header_top_table)
    flow.append(Spacer(0, 3*mm))

    purple_bg = colors.HexColor("#7934E9")
    header_mid_table = Table(
        [
            [
                Paragraph(
                    f"Лист подбора {title_number}",
                    ParagraphStyle(
                        "HeaderWhite",
                        parent=styles["HeaderDejaVu"],
                        textColor=colors.white,
                        fontName="DejaVu",
                        fontSize=14,
                    )
                )
            ]
        ],
        colWidths=[170*mm],
    )
    header_mid_table.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,-1), purple_bg),
        ("LEFTPADDING", (0,0), (-1,-1), 3*mm),
        ("RIGHTPADDING",(0,0), (-1,-1), 3*mm),
        ("TOPPADDING",  (0,0), (-1,-1), 2*mm),
        ("BOTTOMPADDING",(0,0), (-1,-1), 2*mm),
    ]))
    flow.append(header_mid_table)
    flow.append(Spacer(0, 2*mm))

    qty_table = Table(
        [[Paragraph(f"Количество товаров: {len(rows)}", styles["NormalDejaVu"])]],
        colWidths=[170*mm],
    )
    qty_table.setStyle(TableStyle([
        ("LEFTPADDING", (0,0), (-1,-1), 0),
        ("VALIGN", (0,0), (-1,-1), "TOP"),
    ]))
    flow.append(qty_table)
    flow.append(Spacer(0, 4*mm))

    table_data: List[List[Any]] = []
    table_data.append([
        Paragraph("№ задания", styles["TableHeader"]),
        Paragraph("Фото", styles["TableHeader"]),
        Paragraph("Бренд", styles["TableHeader"]),
        Paragraph("Наименование", styles["TableHeader"]),
        Paragraph("Размер", styles["TableHeader"]),
        Paragraph("Цвет", styles["TableHeader"]),
        Paragraph("Артикул продавца", styles["TableHeader"]),
        Paragraph("Стикер", styles["TableHeader"]),
    ])

    for r in rows:
        rl_img = _pil_bytes_to_rlimage(r.get("photo_bytes"), max_w_mm=20.0, max_h_mm=20.0)
        table_data.append([
            Paragraph(str(r.get("orderId","")), styles["CellCenter"]),
            rl_img,
            Paragraph(str(r.get("brand","") or ""), styles["CellCenter"]),
            Paragraph(str(r.get("name","") or ""), styles["CellLeft"]),
            Paragraph(str(r.get("size","") or ""), styles["CellCenter"]),
            Paragraph(str(r.get("color","") or ""), styles["CellCenter"]),
            Paragraph(str(r.get("vendor","") or ""), styles["CellLeft"]),
            Paragraph(str(r.get("sticker","") or ""), styles["CellCenter"]),
        ])

    col_widths = [
        18*mm, 22*mm, 20*mm, 50*mm, 18*mm, 20*mm, 25*mm, 25*mm,
    ]
    tbl = Table(table_data, colWidths=col_widths, repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#EEEEEE")),
        ("VALIGN", (0,0), (-1,0), "MIDDLE"),
        ("ALIGN", (0,0), (-1,0), "CENTER"),
        ("GRID", (0,0), (-1,-1), 0.5, colors.grey),
        ("VALIGN", (0,1), (-1,-1), "MIDDLE"),
    ]))

    flow.append(tbl)
    doc.build(flow)


def draw_datamatrix_on_canvas(c: canvas.Canvas, kiz_full: str, kiz_human: str, w_pts: float, h_pts: float):
    raw_value = kiz_full or ""
    if not raw_value:
        return
    try:
        kiz_norm = strip_gs_separators(raw_value)
    except ValueError:
        kiz_norm = raw_value.replace("\x1d", "")
    if not kiz_norm:
        return

    dm = createBarcodeDrawing("ECC200DataMatrix", value=kiz_norm, humanReadable=False)

    orig_w, orig_h = float(dm.width), float(dm.height)
    base_fill = 0.70
    shrink_ratio = 0.70
    scale_factor = base_fill * shrink_ratio
    scale = min(
        (w_pts * scale_factor) / orig_w,
        (h_pts * scale_factor) / orig_h,
    )

    dm.scale(scale, scale)
    scaled_w, scaled_h = orig_w * scale, orig_h * scale

    c.saveState()
    c.translate(w_pts / 2.0, h_pts / 2.0)
    c.rotate(90)

    x = -scaled_w / 2.0
    y = -scaled_h / 2.0
    renderPDF.draw(dm, c, x, y)

    try:
        c.setFont("Helvetica", 6)
        try:
            display = human_readable_kiz(kiz_norm)
        except ValueError:
            display = (kiz_human or kiz_norm).replace("\x1d", "")
        c.drawCentredString(0, -h_pts / 2.0 + 2 * mm, display)
    except Exception:
        pass

    c.restoreState()


def build_labels_pdf(pairs: List[dict], out_pdf: Path, label_mm: str, with_kiz: bool):
    w_pts, h_pts = mm_to_pts(label_mm)
    c = canvas.Canvas(str(out_pdf), pagesize=(w_pts, h_pts))

    def draw_wb_sticker(png_bytes: Optional[bytes], fallback_text: str):
        if not png_bytes:
            img = Image.new("RGB", (600, 400), "white")
            d = ImageDraw.Draw(img)
            d.text((40, 180), fallback_text, fill="black")
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            png_bytes = buf.getvalue()

        buf = io.BytesIO(png_bytes)
        img = Image.open(buf)
        iw, ih = img.size
        pad = 4
        scale = min(
            (w_pts - 2 * pad) / iw,
            (h_pts - 2 * pad) / ih,
        )
        new_w, new_h = iw * scale, ih * scale
        x, y = (w_pts - new_w) / 2, (h_pts - new_h) / 2
        buf.seek(0)
        c.drawImage(
            ImageReader(buf),
            x, y,
            width=new_w,
            height=new_h,
            mask="auto",
        )

    for p in pairs:
        draw_wb_sticker(
            p.get("wb_png"),
            f"NO WB STICKER\norder {p.get('orderId')}",
        )
        c.showPage()

        if with_kiz:
            draw_datamatrix_on_canvas(c, p.get("kiz_full", p.get("kiz", "")), p.get("kiz_human", ""), w_pts, h_pts)
            c.showPage()

    c.save()


def _border_all():
    thin = Side(style="thin", color="808080")
    return Border(left=thin, right=thin, top=thin, bottom=thin)


def write_filled_excel(raw_path: Path, filled_path: Path, idx_map: dict):
    wb = load_workbook(raw_path)
    ws = wb.active

    headers = [c.value if c.value is not None else "" for c in ws[1]]
    if "КИЗ" in headers:
        current_idx = headers.index("КИЗ") + 1
        if current_idx != 3:
            ws.insert_cols(3)
            ws.cell(row=1, column=3, value="КИЗ")
            for r in range(2, ws.max_row + 1):
                ws.cell(
                    row=r,
                    column=3,
                    value=ws.cell(
                        row=r,
                        column=current_idx if current_idx < 3 else current_idx + 1,
                    ).value,
                )
            ws.delete_cols(current_idx if current_idx < 3 else current_idx + 1)
            kiz_col_idx = 3
        else:
            kiz_col_idx = 3
    else:
        ws.insert_cols(3)
        ws.cell(row=1, column=3, value="КИЗ")
        kiz_col_idx = 3

    for ridx, kz in idx_map.items():
        value = kz or ""
        if value:
            try:
                value = strip_gs_separators(value)
            except ValueError:
                value = value.replace("\x1d", "")
        ws.cell(row=ridx + 2, column=kiz_col_idx, value=value)

    wb.save(filled_path)
