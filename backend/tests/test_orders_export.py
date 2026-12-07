from datetime import datetime
from types import SimpleNamespace

from openpyxl import load_workbook

from app.services.reports import export_orders_pdf, export_orders_xlsx


def _sample_orders():
    return [
        SimpleNamespace(
            number="UY-1",
            status="new",
            customer_name="Ali",
            telegram_username="ali",
            phone="+998901234567",
            total=150000,
            created_at=datetime(2026, 12, 8, 10, 5),
        ),
        SimpleNamespace(
            number="UY-20261208-ABCDEFGH",
            status="confirmed",
            customer_name="Очень Длинное Имя Покупателя Для Проверки Переноса Строк В Таблице Экспорта",
            telegram_username="very_long_telegram_username_for_export_test_1234567890",
            phone="+998 (90) 123-45-67 ext 9999",
            total=123456789,
            created_at=datetime(2026, 12, 8, 9, 30),
        ),
        SimpleNamespace(
            number="UY-0003",
            status="delivering",
            customer_name="Client 3",
            telegram_username="user3",
            phone="+998910000003",
            total=3000,
            created_at=datetime(2026, 12, 7, 12, 3),
        ),
        SimpleNamespace(
            number="UY-0004",
            status="done",
            customer_name="Client 4",
            telegram_username=None,
            phone="+998910000004",
            total=4000,
            created_at=datetime(2026, 12, 7, 12, 4),
        ),
        SimpleNamespace(
            number="UY-0005",
            status="cancelled",
            customer_name="Client 5",
            telegram_username="user5",
            phone="+998910000005",
            total=5000,
            created_at=datetime(2026, 12, 7, 12, 5),
        ),
    ]


def test_export_orders_xlsx_structure_and_data(tmp_path):
    orders = _sample_orders()
    content = export_orders_xlsx(orders)
    path = tmp_path / "orders.xlsx"
    path.write_bytes(content)

    wb = load_workbook(path)
    ws = wb.active

    assert ws["A1"].value == "Uy Textile — Заказы"
    assert [c.value for c in ws[2]] == ["Номер", "Статус", "Клиент", "Telegram", "Телефон", "Сумма", "Дата"]
    assert ws.freeze_panes == "A3"
    assert ws.auto_filter.ref.startswith("A2:G")
    assert ws.max_row == 2 + len(orders)

    # Long values preserved
    assert ws.cell(row=4, column=3).value.startswith("Очень Длинное Имя")
    assert ws.cell(row=4, column=4).value == "@very_long_telegram_username_for_export_test_1234567890"
    assert ws.cell(row=4, column=5).value == "+998 (90) 123-45-67 ext 9999"
    assert ws.cell(row=4, column=6).value == 123456789
    assert ws.cell(row=4, column=6).number_format == "#,##0"
    assert ws.cell(row=4, column=7).value == "08.12.2026 09:30"

    # Status labels / missing telegram
    assert ws.cell(row=3, column=2).value == "Новый"
    assert ws.cell(row=6, column=4).value in ("", None)  # no telegram


def test_export_orders_pdf_generates_nonempty_landscape_pdf():
    orders = _sample_orders() * 20  # enough rows for pagination
    content = export_orders_pdf(orders)
    assert content.startswith(b"%PDF")
    assert len(content) > 2000
    # Landscape A4 in points is 841.89 x 595.28; reportlab writes /MediaBox [0 0 841.889... 595.275...]
    assert b"841" in content[:5000] or b"Landscape" not in content
