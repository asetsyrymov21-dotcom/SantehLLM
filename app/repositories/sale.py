from __future__ import annotations

from typing import Sequence

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db import models
from app.schemas import SaleCreate


class SaleRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, sale_id: int) -> models.Sale | None:
        return self.session.get(models.Sale, sale_id)

    def get_by_number(self, sale_number: str) -> models.Sale | None:
        stmt = select(models.Sale).where(models.Sale.sale_number == sale_number)
        return self.session.scalar(stmt)

    def list(self, *, offset: int = 0, limit: int = 100) -> Sequence[models.Sale]:
        stmt = select(models.Sale).offset(offset).limit(limit)
        return self.session.scalars(stmt).all()

    def create(
        self,
        data: SaleCreate,
        *,
        items: list[dict],
        total_amount: float,
    ) -> models.Sale:
        """Insert a draft sale. `items` are already priced by the service."""
        sale = models.Sale(
            sale_number=data.sale_number,
            sale_date=data.sale_date,
            source_type=data.source_type,
            status=models.SaleStatus.DRAFT,
            customer_name=data.customer_name,
            total_amount=total_amount,
            currency=data.currency,
            raw_input_text=data.raw_input_text,
            created_by=None,
        )
        self.session.add(sale)
        self.session.flush()
        for item in items:
            self.session.add(models.SaleItem(sale_id=sale.id, **item))
        self.session.flush()
        return sale

    def transition_status(
        self,
        sale_id: int,
        *,
        from_status: models.SaleStatus,
        to_status: models.SaleStatus,
    ) -> bool:
        """Atomically move a sale from one status to another.

        Returns False if the sale was not in `from_status` (for example, a
        concurrent request already confirmed it). The UPDATE takes a row lock,
        so two parallel confirms cannot both succeed.
        """
        result = self.session.execute(
            update(models.Sale)
            .where(models.Sale.id == sale_id, models.Sale.status == from_status)
            .values(status=to_status)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    def update_status(self, sale: models.Sale, status: models.SaleStatus) -> models.Sale:
        sale.status = status
        self.session.add(sale)
        self.session.flush()
        return sale

    def add_document(self, sale: models.Sale, document: models.Document) -> None:
        sale.documents.append(document)
        self.session.add(sale)
        self.session.flush()
