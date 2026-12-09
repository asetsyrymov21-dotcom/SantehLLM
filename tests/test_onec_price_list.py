"""1C "Прейскурант" import: products, prices and stock from one file."""
from __future__ import annotations

import io

import openpyxl
import pytest
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.db import models
from app.db.base import Base
from app.services.stock_import.onec_price_list import (
    PriceListFormatError,
    import_onec_price_list,
    looks_like_onec_price_list,
    parse_onec_price_list,
)


@compiles(BigInteger, "sqlite")
def _bigint_as_integer(type_, compiler, **kw):
    return "INTEGER"


TABLES = [
    models.User.__table__,
    models.Product.__table__,
    models.Inventory.__table__,
    models.StockMovement.__table__,
]

HEADER = [
    "Фото", None, None, "Номенклатура", None, None, None, "Артикул",
    "Номенклатура остаток количество", "Штрихкод", "Крупный опт", "Оптовая",
    "Рекомендованная розничная", "Итого",
]


def _row(name, sku=None, qty=None, barcode=None, p1=None, p2=None, p3=None):
    return [None, None, None, name, None, None, None, sku, qty, barcode, p1, p2, p3, p3]


def _price_list(products, date="02.12.2026 0:00:00") -> bytes:
    """products: list of (level, row-values) — groups have only a name."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append([])
    ws.append(["Прейскурант"])
    ws.append([])
    ws.append(["Параметры:", None, f"Дата прайса: {date}"])
    ws.append([])
    ws.append(HEADER)
    ws.append([None] * 10 + ["Цена", "Цена", "Цена", "Цена"])
    for level, values in products:
        ws.append(values)
        ws.row_dimensions[ws.max_row].outlineLevel = level
    ws.append(["Итого"] + [None] * 13)
    ws.cell(ws.max_row, 4, "Итого")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


SAMPLE = [
    (1, _row("Товары для дальнейшей реализации")),
    (2, _row("CETUS TM")),
    (3, _row("CETUS Акриловые ванны (Сибпласт)")),
    (4, _row("Ванна Alba 1500", "ALB150", 143, "4650368601058", 40300, 44330, 56400)),
    (4, _row("Ванна Alba 1700", "ALB170", 12, None, 42500, 46750, 59500)),
    (3, _row("Подводка")),
    (4, _row("Подводка 100 см CETUS", "100 см 1/2 FF", 444, None, 550, 605, 715)),
    (2, _row("ROSSINKA ТМ (Русская Арматура)")),
    (3, _row("Изливы")),
    (4, _row("Гибкий излив, хром")),
    (5, _row("Гибкий излив, хром", "AC-25", 4, None, 3950, 4345, 5100)),
    (5, _row("Гибкий излив, хром", "AC-25", 121, None, 3950, 4345, 5100)),
    (4, _row("Крепление SP007CS", "SP007CS", 2, None, 1500, 1650, 1900)),
    (4, _row("Уплотнительная панель SP007CS", "SP007CS", 2, None, 600, 660, 800)),
    (4, _row("Крепление без артикула", None, 100, None, 900, 990, 1200)),
]


@pytest.fixture()
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=TABLES)
    with sessionmaker(bind=engine)() as s:
        yield s


def _stock(session, sku):
    product = session.scalar(select(models.Product).where(models.Product.sku == sku))
    inv = session.scalar(
        select(models.Inventory).where(models.Inventory.product_id == product.id)
    )
    return float(inv.stock_doc)


def test_detects_price_list_and_not_a_plain_stock_file():
    assert looks_like_onec_price_list(_price_list(SAMPLE))

    wb = openpyxl.Workbook()
    wb.active.append(["Артикул", "Количество"])
    wb.active.append(["F1002", 5])
    buf = io.BytesIO()
    wb.save(buf)
    assert not looks_like_onec_price_list(buf.getvalue())
    assert not looks_like_onec_price_list(b"not a zip")


def test_parse_takes_brand_category_prices_and_merges_repeats():
    parsed = parse_onec_price_list(_price_list(SAMPLE))
    by_sku = {item.sku: item for item in parsed.items}

    assert parsed.price_date == "02.12.2026"
    alba = by_sku["ALB150"]
    assert alba.brand == "CETUS"
    assert alba.category == "CETUS Акриловые ванны (Сибпласт)"
    assert (alba.price_large_wholesale, alba.price_wholesale, alba.price_retail) == (
        40300, 44330, 56400,
    )
    assert alba.barcode == "4650368601058"
    assert by_sku["AC-25"].brand == "ROSSINKA (Русская Арматура)"
    # A 1C parent row with the product's own name is not its category.
    assert by_sku["AC-25"].category == "Изливы"
    # Same article and name twice: one product, stock added up.
    assert by_sku["AC-25"].qty == 125
    assert parsed.merged_duplicates == 1
    # Same article, different products: first kept, conflict reported.
    assert by_sku["SP007CS"].name == "Крепление SP007CS"
    assert len(parsed.sku_conflicts) == 1
    assert parsed.skipped_no_sku == ["Крепление без артикула"]


def test_import_creates_products_with_large_wholesale_price_and_stock(session):
    result = import_onec_price_list(session, _price_list(SAMPLE), "ост.xlsx")
    session.commit()

    assert result.created == 5
    product = session.scalar(select(models.Product).where(models.Product.sku == "ALB150"))
    assert float(product.price) == 40300
    assert product.attributes_json["price_type"] == "Крупный опт"
    assert product.attributes_json["prices"]["retail"] == 56400
    assert _stock(session, "ALB150") == 143
    assert _stock(session, "AC-25") == 125
    movements = session.scalars(select(models.StockMovement)).all()
    assert len(movements) == 5


def test_reimport_updates_and_zeroes_items_missing_from_new_list(session):
    import_onec_price_list(session, _price_list(SAMPLE), "first.xlsx")
    session.commit()

    second = [row for row in SAMPLE if row[1][7] != "ALB170"]
    second = [
        (lvl, _row("Ванна Alba 1500", "ALB150", 100, None, 41000, 45000, 57000))
        if vals[7] == "ALB150" else (lvl, vals)
        for lvl, vals in second
    ]
    result = import_onec_price_list(session, _price_list(second), "second.xlsx")
    session.commit()

    assert result.created == 0
    assert result.stock_zeroed == 1
    assert _stock(session, "ALB170") == 0
    assert _stock(session, "ALB150") == 100
    product = session.scalar(select(models.Product).where(models.Product.sku == "ALB150"))
    assert float(product.price) == 41000


def test_existing_product_matched_by_normalized_sku(session):
    session.add(models.Product(sku="alb150", name="старое имя", brand="X"))
    session.commit()

    result = import_onec_price_list(session, _price_list(SAMPLE), "ост.xlsx")
    session.commit()

    assert result.created == 4 and result.updated == 1
    assert session.scalar(
        select(models.Product).where(models.Product.sku == "alb150")
    ).name == "Ванна Alba 1500"


def test_products_from_other_sources_are_not_zeroed(session):
    session.add(models.Product(sku="F1002", name="FRAP", brand="FRAP"))
    session.commit()
    result = import_onec_price_list(session, _price_list(SAMPLE), "ост.xlsx")
    assert result.stock_zeroed == 0


def test_file_without_header_is_rejected():
    wb = openpyxl.Workbook()
    wb.active.append(["что-то другое"])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(PriceListFormatError):
        parse_onec_price_list(buf.getvalue())
