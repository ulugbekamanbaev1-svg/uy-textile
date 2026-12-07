from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
from io import BytesIO, StringIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

PERIOD_DAYS = {"day": 1, "week": 7, "month": 30}

PERIOD_LABELS = {
    "ru": {"day": "За день", "week": "За неделю", "month": "За месяц"},
    "uz": {"day": "Kunlik", "week": "Haftalik", "month": "Oylik"},
    "uzc": {"day": "Кунлик", "week": "Ҳафталик", "month": "Ойлик"},
}


def period_days(period: str) -> int:
    return PERIOD_DAYS.get(period, 30)


def period_label(period: str, lang: str = "ru") -> str:
    labels = PERIOD_LABELS.get(lang, PERIOD_LABELS["ru"])
    return labels.get(period, labels["month"])


def _money(value: int | float) -> str:
    return f"{int(round(value)):,}".replace(",", " ") + " so'm"


def _find_font() -> str | None:
    candidates = [
        Path(r"C:\Windows\Fonts\arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/dejavu/DejaVuSans.ttf"),
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    return None


def build_report_data(analytics: dict, period: str, lang: str = "ru") -> dict:
    today = date.today()
    days = period_days(period)
    start = today - timedelta(days=days - 1)
    return {
        "title": {
            "ru": "Отчёт магазина Farrux shop (Hozorosp)",
            "uz": "Farrux shop (Hozorosp) do'kon hisoboti",
            "uzc": "Farrux shop (Hozorosp) дўкон ҳисоби",
        }.get(lang, "Отчёт магазина Farrux shop (Hozorosp)"),
        "period": period_label(period, lang),
        "range": f"{start.isoformat()} — {today.isoformat()}",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "metrics": [
            ("Выручка" if lang == "ru" else "Tushum" if lang == "uz" else "Тушум", _money(analytics.get("revenue", 0))),
            ("Заказы" if lang == "ru" else "Buyurtmalar" if lang == "uz" else "Буюртмалар", str(analytics.get("orders", 0))),
            ("Средний чек" if lang == "ru" else "O'rtacha chek" if lang == "uz" else "Ўртача чек", _money(analytics.get("average_order", 0))),
            ("Себестоимость" if lang == "ru" else "Tannarx" if lang == "uz" else "Таннарх", _money(analytics.get("cost", 0))),
            ("Валовая прибыль" if lang == "ru" else "Yalpi foyda" if lang == "uz" else "Ялпи фойда", _money(analytics.get("gross_profit", 0))),
            ("Расходы" if lang == "ru" else "Xarajatlar" if lang == "uz" else "Харажатлар", _money(analytics.get("expenses", 0))),
            ("Чистая прибыль" if lang == "ru" else "Sof foyda" if lang == "uz" else "Соф фойда", _money(analytics.get("net_profit", 0))),
        ],
        "top_products": analytics.get("top_products", []),
        "product_profits": analytics.get("product_profits", []),
    }


def export_xlsx(analytics: dict, period: str, lang: str = "ru") -> bytes:
    data = build_report_data(analytics, period, lang)
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"

    title_font = Font(size=16, bold=True, color="FFFFFF")
    head_font = Font(bold=True, color="FFFFFF")
    fill = PatternFill("solid", fgColor="2E3A2F")
    light = PatternFill("solid", fgColor="F3F5EF")

    ws.merge_cells("A1:F1")
    cell = ws["A1"]
    cell.value = data["title"]
    cell.font = title_font
    cell.fill = fill
    cell.alignment = Alignment(horizontal="center")

    ws["A2"] = "Период" if lang == "ru" else "Davr" if lang == "uz" else "Давр"
    ws["B2"] = data["period"]
    ws["A3"] = "Диапазон" if lang == "ru" else "Oraliq" if lang == "uz" else "Оралиқ"
    ws["B3"] = data["range"]
    ws["A4"] = "Сформирован" if lang == "ru" else "Yaratilgan" if lang == "uz" else "Яратилган"
    ws["B4"] = data["generated_at"]

    ws.append([])
    ws.append(["Показатель" if lang == "ru" else "Ko'rsatkich" if lang == "uz" else "Кўрсаткич", "Значение" if lang == "ru" else "Qiymat" if lang == "uz" else "Қиймат"])
    for col, c in enumerate(ws[6], start=1):
        c.font = head_font
        c.fill = fill
    for name, value in data["metrics"]:
        ws.append([name, value])

    ws.append([])
    start_row = ws.max_row + 1
    headers = [
        "Товар" if lang == "ru" else "Mahsulot" if lang == "uz" else "Маҳсулот",
        "Продано" if lang == "ru" else "Sotilgan" if lang == "uz" else "Сотилган",
        "Выручка" if lang == "ru" else "Tushum" if lang == "uz" else "Тушум",
        "Себестоимость" if lang == "ru" else "Tannarx" if lang == "uz" else "Таннарх",
        "Валовая прибыль" if lang == "ru" else "Yalpi foyda" if lang == "uz" else "Ялпи фойда",
    ]
    ws.append(headers)
    for c in ws[start_row]:
        c.font = head_font
        c.fill = fill

    for i, p in enumerate(data["product_profits"]):
        row = [
            p.get(f"name_{lang}", p.get("name_ru", "")),
            p.get("quantity", 0),
            p.get("revenue", 0),
            p.get("cost", 0),
            p.get("profit", 0),
        ]
        ws.append(row)
        if i % 2 == 0:
            for cell in ws[ws.max_row]:
                cell.fill = light

    widths = [36, 14, 18, 18, 18, 18]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_pdf(analytics: dict, period: str, lang: str = "ru") -> bytes:
    data = build_report_data(analytics, period, lang)
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=14 * mm)
    styles = getSampleStyleSheet()
    font_path = _find_font()

    font_name = "Helvetica"
    font_name_bold = "Helvetica-Bold"
    if font_path:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        try:
            pdfmetrics.registerFont(TTFont("AppSans", font_path))
            # try bold next to regular
            bold_path = font_path.replace("arial.ttf", "arialbd.ttf").replace("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")
            if Path(bold_path).exists():
                pdfmetrics.registerFont(TTFont("AppSansBold", bold_path))
                font_name_bold = "AppSansBold"
            else:
                font_name_bold = "AppSans"
            font_name = "AppSans"
        except Exception:
            pass

    title_style = ParagraphStyle("T", parent=styles["Title"], fontName=font_name_bold, fontSize=18, leading=22, textColor=colors.HexColor("#2E3A2F"))
    normal = ParagraphStyle("N", parent=styles["Normal"], fontName=font_name, fontSize=10, leading=13)
    small = ParagraphStyle("S", parent=styles["Normal"], fontName=font_name, fontSize=9, leading=12, textColor=colors.HexColor("#555555"))

    story = [Paragraph(data["title"], title_style), Spacer(1, 4 * mm)]
    story.append(Paragraph(f"{data['period']} | {data['range']}", normal))
    story.append(Paragraph(data["generated_at"], small))
    story.append(Spacer(1, 5 * mm))

    metric_rows = [["Показатель" if lang == "ru" else "Ko'rsatkich" if lang == "uz" else "Кўрсаткич", "Значение" if lang == "ru" else "Qiymat" if lang == "uz" else "Қиймат"]]
    metric_rows += data["metrics"]
    mt = Table(metric_rows, colWidths=[90 * mm, 80 * mm])
    mt.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2E3A2F")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), font_name),
        ("FONTNAME", (0, 0), (-1, 0), font_name_bold),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F5EF")]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D7DDD0")),
        ("PADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(mt)
    story.append(Spacer(1, 6 * mm))

    story.append(Paragraph("Популярные товары / Прибыль по товарам" if lang == "ru" else "Mahsulotlar bo'yicha foyda" if lang == "uz" else "Маҳсулотлар бўйича фойда", ParagraphStyle("H2", parent=styles["Heading3"], fontName=font_name_bold, fontSize=12, textColor=colors.HexColor("#2E3A2F"))))
    story.append(Spacer(1, 2 * mm))

    headers = [
        "Товар" if lang == "ru" else "Mahsulot" if lang == "uz" else "Маҳсулот",
        "Кол-во" if lang == "ru" else "Soni" if lang == "uz" else "Сони",
        "Выручка" if lang == "ru" else "Tushum" if lang == "uz" else "Тушум",
        "Прибыль" if lang == "ru" else "Foyda" if lang == "uz" else "Фойда",
    ]
    rows = [headers]
    for p in data["product_profits"][:20]:
        rows.append([
            Paragraph(str(p.get(f"name_{lang}", p.get("name_ru", "")))[:60], normal),
            str(round(float(p.get("quantity", 0)), 2)),
            _money(p.get("revenue", 0)),
            _money(p.get("profit", 0)),
        ])
    if len(rows) == 1:
        rows.append(["-", "0", _money(0), _money(0)])

    pt = Table(rows, colWidths=[78 * mm, 20 * mm, 36 * mm, 36 * mm])
    pt.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2E3A2F")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), font_name),
        ("FONTNAME", (0, 0), (-1, 0), font_name_bold),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F5EF")]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D7DDD0")),
        ("PADDING", (0, 0), (-1, -1), 4),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(pt)

    doc.build(story)
    return buf.getvalue()


ORDER_HEADERS = {
    "ru": ["Номер", "Статус", "Клиент", "Telegram", "Телефон", "Сумма", "Дата"],
    "uz": ["Raqam", "Holat", "Mijoz", "Telegram", "Telefon", "Summa", "Sana"],
    "uzc": ["Рақам", "Ҳолат", "Мижоз", "Telegram", "Телефон", "Сумма", "Сана"],
    "en": ["Number", "Status", "Customer", "Telegram", "Phone", "Amount", "Date"],
}

STATUS_LABELS = {
    "ru": {"new": "Новый", "confirmed": "Подтвержден", "delivering": "Доставляется", "done": "Доставлен", "cancelled": "Отменен"},
    "uz": {"new": "Yangi", "confirmed": "Tasdiqlangan", "delivering": "Yetkazilmoqda", "done": "Yetkazilgan", "cancelled": "Bekor qilingan"},
    "uzc": {"new": "Янги", "confirmed": "Тасдиқланган", "delivering": "Етказилмоқда", "done": "Етказилган", "cancelled": "Бекор қилинган"},
    "en": {"new": "New", "confirmed": "Confirmed", "delivering": "Delivering", "done": "Done", "cancelled": "Cancelled"},
}


def _status_label(status: str | None, lang: str = "ru") -> str:
    key = (status or "").strip().lower()
    labels = STATUS_LABELS.get(lang, STATUS_LABELS["ru"])
    return labels.get(key, key or "-")


def _format_dt(value) -> str:
    if not value:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%d.%m.%Y %H:%M")
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).strftime("%d.%m.%Y %H:%M")
    except Exception:
        return str(value)


def _safe_text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _telegram_display(value) -> str:
    text = _safe_text(value)
    if not text:
        return ""
    return text if text.startswith("@") else f"@{text}"


def orders_to_rows(orders: list, lang: str = "ru") -> list[list]:
    rows: list[list] = [ORDER_HEADERS.get(lang, ORDER_HEADERS["ru"])]

    for order in orders:
        rows.append(
            [
                _safe_text(getattr(order, "number", "")),
                _status_label(getattr(order, "status", ""), lang),
                _safe_text(getattr(order, "customer_name", "")),
                _telegram_display(getattr(order, "telegram_username", "")),
                _safe_text(getattr(order, "phone", "")),
                int(getattr(order, "total", 0) or 0),
                _format_dt(getattr(order, "created_at", None)),
            ]
        )

    return rows


def export_orders_xlsx(orders: list, lang: str = "ru") -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Orders"

    title = "Uy Textile — Заказы"
    headers = ORDER_HEADERS.get(lang, ORDER_HEADERS["ru"])
    head_font = Font(bold=True, color="FFFFFF")
    title_font = Font(size=15, bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="2E3A2F")
    alt_fill = PatternFill("solid", fgColor="F4F7F1")
    thin = Side(style="thin", color="D7DDD0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    title_cell = ws.cell(row=1, column=1, value=title)
    title_cell.font = title_font
    title_cell.fill = head_fill
    title_cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 24

    for col, header in enumerate(headers, start=1):
        cell = ws.cell(row=2, column=col, value=header)
        cell.font = head_font
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border

    ws.freeze_panes = "A3"
    ws.auto_filter.ref = f"A2:{get_column_letter(len(headers))}{max(2, len(orders) + 2)}"
    ws.row_dimensions[2].height = 20

    for idx, order in enumerate(orders, start=0):
        row_values = orders_to_rows([order], lang)[1]
        row_num = idx + 3
        for col, value in enumerate(row_values, start=1):
            cell = ws.cell(row=row_num, column=col, value=value)
            cell.border = border
            if col == 6:  # Amount
                cell.number_format = '#,##0'
                cell.alignment = Alignment(horizontal="right", vertical="top")
            elif col == 7:  # Date
                cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=False)
            else:
                cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=(col in (3, 4, 5)))
            if idx % 2 == 1:
                cell.fill = alt_fill

    widths = {
        1: 18,  # Number
        2: 16,  # Status
        3: 28,  # Customer
        4: 28,  # Telegram
        5: 20,  # Phone
        6: 16,  # Amount
        7: 20,  # Date
    }
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width

    for col in range(1, len(headers) + 1):
        max_len = len(str(headers[col - 1]))
        for row in ws.iter_rows(min_row=3, min_col=col, max_col=col):
            v = row[0].value
            if v is None:
                continue
            max_len = max(max_len, len(str(v)))
        cap = 42 if col in (3, 4) else 24
        ws.column_dimensions[get_column_letter(col)].width = max(widths.get(col, 12), min(max_len + 2, cap))

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_orders_pdf(orders: list, lang: str = "ru") -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
    )
    styles = getSampleStyleSheet()
    font_path = _find_font()
    font_name = "Helvetica"
    font_name_bold = "Helvetica-Bold"
    if font_path:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        try:
            pdfmetrics.registerFont(TTFont("AppSans", font_path))
            bold_path = font_path.replace("arial.ttf", "arialbd.ttf").replace("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")
            if Path(bold_path).exists():
                pdfmetrics.registerFont(TTFont("AppSansBold", bold_path))
                font_name_bold = "AppSansBold"
            else:
                font_name_bold = "AppSans"
            font_name = "AppSans"
        except Exception:
            pass

    title_style = ParagraphStyle(
        "T", parent=styles["Title"], fontName=font_name_bold, fontSize=16, leading=20,
        textColor=colors.HexColor("#2E3A2F"), spaceAfter=0,
    )
    cell_style = ParagraphStyle(
        "Cell", parent=styles["Normal"], fontName=font_name, fontSize=8.5, leading=10.5,
        textColor=colors.HexColor("#1F2A1F"), wordWrap="CJK",
    )
    cell_center = ParagraphStyle("CellC", parent=cell_style, alignment=1)
    cell_right = ParagraphStyle("CellR", parent=cell_style, alignment=2)
    head_style = ParagraphStyle(
        "Head", parent=styles["Normal"], fontName=font_name_bold, fontSize=9, leading=11,
        textColor=colors.white, alignment=1,
    )

    title = "Uy Textile — Заказы"
    story = [Paragraph(title, title_style), Spacer(1, 4 * mm)]

    headers = ORDER_HEADERS.get(lang, ORDER_HEADERS["ru"])
    rows = [[Paragraph(str(h), head_style) for h in headers]]
    for row in orders_to_rows(orders, lang)[1:]:
        number, status, customer, telegram, phone, amount, created = row
        rows.append([
            Paragraph(_safe_text(number).replace("-", "&#8209;"), cell_style),
            Paragraph(_safe_text(status), cell_center),
            Paragraph(_safe_text(customer), cell_style),
            Paragraph(_safe_text(telegram).replace("@", "&#64;"), cell_style),
            Paragraph(_safe_text(phone), cell_style),
            Paragraph(f"{int(amount):,}".replace(",", " "), cell_right),
            Paragraph(_safe_text(created), cell_center),
        ])

    table = Table(
        rows,
        colWidths=[34 * mm, 28 * mm, 52 * mm, 52 * mm, 38 * mm, 28 * mm, 35 * mm],
        repeatRows=1,
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2E3A2F")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), font_name_bold),
                ("FONTNAME", (0, 1), (-1, -1), font_name),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F4F7F1")]),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#C9D3C0")),
                ("LINEBELOW", (0, 0), (-1, 0), 1, colors.HexColor("#2E3A2F")),
                ("PADDING", (0, 0), (-1, -1), 4),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ALIGN", (1, 1), (1, -1), "CENTER"),
                ("ALIGN", (5, 1), (5, -1), "RIGHT"),
                ("ALIGN", (6, 1), (6, -1), "CENTER"),
            ]
        )
    )
    story.append(table)
    doc.build(story)
    return buf.getvalue()


def export_analytics_csv(analytics: dict, period: str, lang: str = "ru") -> bytes:
    """Экспорт аналитики в CSV: метрики + топ товаров."""
    data = build_report_data(analytics, period, lang)

    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow([data["title"], ""])
    writer.writerow(["Период", data["period"]])
    writer.writerow(["Диапазон", data["range"]])
    writer.writerow(["Сформирован", data["generated_at"]])
    writer.writerow([])
    writer.writerow(["Показатель", "Значение"])
    for name, value in data["metrics"]:
        writer.writerow([name, value])
    writer.writerow([])
    writer.writerow(
        ["Товар", "Количество", "Выручка", "Прибыль"]
    )
    for p in data.get("product_profits", [])[:50]:
        writer.writerow(
            [
                p.get(f"name_{lang}", p.get("name_ru", "")),
                p.get("quantity", 0),
                p.get("revenue", 0),
                p.get("profit", 0),
            ]
        )

    return buffer.getvalue().encode("utf-8")
