"""Race-condition tests for sale confirmation on real PostgreSQL.

SQLite cannot reproduce row locking, so these run only when
TEST_POSTGRES_URL points to an empty throwaway database, e.g.:

    TEST_POSTGRES_URL=postgresql+psycopg2://postgres:pass@localhost:5432/santeh_test pytest tests/test_sales_concurrency_pg.py
"""
from __future__ import annotations

import datetime as dt
import os
import threading
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import models
from app.db.base import Base
from app.schemas import SaleCreate
from app.services.sales import SalesService

PG_URL = os.getenv("TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="TEST_POSTGRES_URL is not set")

TABLES = [
    models.User.__table__,
    models.Product.__table__,
    models.Inventory.__table__,
    models.StockMovement.__table__,
    models.Sale.__table__,
    models.SaleItem.__table__,
    models.Document.__table__,
]
PARALLEL = 8


@pytest.fixture()
def Session():
    engine = create_engine(PG_URL, pool_size=PARALLEL + 2)
    Base.metadata.drop_all(engine, tables=TABLES)
    Base.metadata.create_all(engine, tables=TABLES)
    yield sessionmaker(bind=engine)
    Base.metadata.drop_all(engine, tables=TABLES)
    engine.dispose()


def _make_product(Session, stock: float) -> int:
    with Session() as s:
        p = models.Product(sku=f"SKU-{uuid.uuid4().hex[:8]}", name="Товар", price=100, currency="KZT")
        s.add(p)
        s.flush()
        s.add(models.Inventory(product_id=p.id, stock_doc=stock, stock_fact=stock, reserved_qty=0))
        s.commit()
        return p.id


def _make_sale(Session, product_id: int, qty: float) -> int:
    with Session() as s:
        sale = SalesService(s).create(
            SaleCreate(
                sale_number=f"T-{uuid.uuid4().hex[:12]}",
                sale_date=dt.datetime.now(dt.timezone.utc),
                source_type="telegram_text",
                currency="KZT",
                items=[{"product_id": product_id, "product_name_snapshot": "x", "quantity": qty}],
            )
        )
        return sale.id


def _run_in_parallel(Session, sale_ids: list[int]) -> list[str]:
    barrier = threading.Barrier(len(sale_ids))
    results: list[str] = []
    lock = threading.Lock()

    def worker(sale_id: int) -> None:
        with Session() as s:
            barrier.wait()
            try:
                SalesService(s).confirm(sale_id)
                outcome = "ok"
            except ValueError:
                outcome = "rejected"
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=worker, args=(sid,)) for sid in sale_ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def _stock_and_movements(Session, product_id: int) -> tuple[float, int]:
    with Session() as s:
        stock = s.query(models.Inventory).filter_by(product_id=product_id).one().stock_doc
        movements = s.query(models.StockMovement).filter_by(product_id=product_id).count()
        return float(stock), movements


def test_parallel_confirms_of_one_sale_write_off_once(Session):
    product_id = _make_product(Session, stock=10)
    sale_id = _make_sale(Session, product_id, qty=2)

    _run_in_parallel(Session, [sale_id] * PARALLEL)

    assert _stock_and_movements(Session, product_id) == (8.0, 1)


def test_parallel_sales_cannot_oversell_last_items(Session):
    product_id = _make_product(Session, stock=5)
    sale_ids = [_make_sale(Session, product_id, qty=3) for _ in range(PARALLEL)]

    results = _run_in_parallel(Session, sale_ids)

    assert results.count("ok") == 1
    assert _stock_and_movements(Session, product_id) == (2.0, 1)
