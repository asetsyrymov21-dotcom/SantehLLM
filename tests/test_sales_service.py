"""Sales hardening: server-side pricing, draft-only creation, no double write-off.

Runs on in-memory SQLite. The real race between two parallel confirms is
covered by tests/test_sales_concurrency_pg.py against PostgreSQL.
"""
from __future__ import annotations

import datetime as dt

import pytest
from pydantic import ValidationError
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.db import models
from app.db.base import Base
from app.schemas import SaleCreate
from app.services.sales import SalesService


@compiles(BigInteger, "sqlite")
def _bigint_as_integer(type_, compiler, **kw):  # SQLite autoincrement needs INTEGER
    return "INTEGER"


SALES_TABLES = [
    models.User.__table__,
    models.Product.__table__,
    models.Inventory.__table__,
    models.StockMovement.__table__,
    models.Sale.__table__,
    models.SaleItem.__table__,
    models.Document.__table__,
]


@pytest.fixture()
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=SALES_TABLES)
    Session = sessionmaker(bind=engine)
    with Session() as s:
        yield s


@pytest.fixture()
def product(session):
    p = models.Product(sku="G1017", name="Смеситель", unit="шт", price=15000, currency="KZT")
    session.add(p)
    session.flush()
    session.add(models.Inventory(product_id=p.id, stock_doc=5, stock_fact=5, reserved_qty=0))
    session.commit()
    return p


def _payload(product_id: int | None, qty: float = 2, **item_overrides) -> dict:
    item = {
        "product_id": product_id,
        "product_name_snapshot": "что угодно",
        "quantity": qty,
        "unit_price": 1,
        "line_total": 1,
    }
    item.update(item_overrides)
    return {
        "sale_number": f"T-{dt.datetime.now().timestamp()}",
        "sale_date": dt.datetime(2026, 12, 3, tzinfo=dt.timezone.utc),
        "source_type": "telegram_text",
        "currency": "KZT",
        "items": [item],
    }


def _stock(session, product_id: int) -> float:
    session.expire_all()
    return float(session.query(models.Inventory).filter_by(product_id=product_id).one().stock_doc)


def test_price_comes_from_database_not_from_client(session, product):
    sale = SalesService(session).create(SaleCreate(**_payload(product.id, qty=2)))

    assert float(sale.items[0].unit_price) == 15000
    assert float(sale.items[0].line_total) == 30000
    assert float(sale.total_amount) == 30000
    assert sale.items[0].product_name_snapshot == "Смеситель"


def test_sale_is_always_created_as_draft(session, product):
    data = _payload(product.id)
    data["status"] = "confirmed"  # attacker tries to skip confirmation
    data["total_amount"] = 1
    sale = SalesService(session).create(SaleCreate(**data))

    assert sale.status == models.SaleStatus.DRAFT
    assert _stock(session, product.id) == 5  # nothing written off yet


@pytest.mark.parametrize("qty", [0, -5])
def test_non_positive_quantity_is_rejected(qty):
    with pytest.raises(ValidationError):
        SaleCreate(**_payload(1, qty=qty))


def test_unknown_product_is_rejected(session, product):
    with pytest.raises(LookupError):
        SalesService(session).create(SaleCreate(**_payload(999_999)))


def test_free_form_line_requires_price(session):
    with pytest.raises(ValueError):
        SalesService(session).create(SaleCreate(**_payload(None, unit_price=None)))


def test_confirm_writes_off_stock_once(session, product):
    service = SalesService(session)
    sale = service.create(SaleCreate(**_payload(product.id, qty=2)))

    first = service.confirm(sale.id)
    second = service.confirm(sale.id)  # double tap

    assert first.status == second.status == models.SaleStatus.CONFIRMED
    assert _stock(session, product.id) == 3


def test_confirm_fails_without_enough_stock_and_keeps_draft(session, product):
    service = SalesService(session)
    sale = service.create(SaleCreate(**_payload(product.id, qty=10)))

    with pytest.raises(ValueError, match="Недостаточно"):
        service.confirm(sale.id)

    assert service.get(sale.id).status == models.SaleStatus.DRAFT
    assert _stock(session, product.id) == 5


def test_cancel_returns_stock_once(session, product):
    service = SalesService(session)
    sale = service.create(SaleCreate(**_payload(product.id, qty=2)))
    service.confirm(sale.id)

    service.cancel(sale.id)
    service.cancel(sale.id)

    assert service.get(sale.id).status == models.SaleStatus.CANCELLED
    assert _stock(session, product.id) == 5


def test_draft_cannot_be_cancelled(session, product):
    service = SalesService(session)
    sale = service.create(SaleCreate(**_payload(product.id)))

    with pytest.raises(ValueError):
        service.cancel(sale.id)
