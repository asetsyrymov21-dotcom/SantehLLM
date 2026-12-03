from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Sequence

from sqlalchemy.orm import Session

from app.db import models
from app.repositories.inventory import InventoryRepository
from app.repositories.sale import SaleRepository
from app.schemas import SaleCreate, SaleRead


class SalesService:
    def __init__(self, session: Session):
        self.session = session
        self.repo = SaleRepository(session)
        self.inventory_repo = InventoryRepository(session)

    def create(self, payload: SaleCreate) -> SaleRead:
        """Create a draft sale with prices taken from the database."""
        items: list[dict] = []
        total = Decimal("0")
        for item in payload.items:
            qty = Decimal(str(item.quantity))
            if item.product_id is not None:
                product = self.session.get(models.Product, item.product_id)
                if product is None:
                    raise LookupError(f"Товар {item.product_id} не найден")
                unit_price = Decimal(str(product.price or 0))
                name = product.name
                sku = product.sku
                unit = product.unit or item.unit
            else:
                # Free-form line outside the catalog: no stock impact,
                # the price has to come from the request.
                if item.unit_price is None:
                    raise ValueError("Для позиции без товара нужна цена unit_price")
                unit_price = Decimal(str(item.unit_price))
                name = item.product_name_snapshot
                sku = item.sku_snapshot
                unit = item.unit
            line_total = (unit_price * qty).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            total += line_total
            items.append(
                {
                    "product_id": item.product_id,
                    "product_name_snapshot": name,
                    "sku_snapshot": sku,
                    "quantity": qty,
                    "unit": unit,
                    "unit_price": unit_price,
                    "line_total": line_total,
                }
            )

        sale = self.repo.create(payload, items=items, total_amount=total)
        self.session.commit()
        return SaleRead.model_validate(sale, from_attributes=True)

    def confirm(self, sale_id: int) -> SaleRead:
        """Confirm a draft and write off stock in one transaction.

        Status change and every stock decrement are single atomic UPDATEs,
        so a double tap or two parallel requests cannot write stock off twice.
        """
        sale = self.repo.get(sale_id)
        if not sale:
            raise ValueError("Sale not found")

        if not self.repo.transition_status(
            sale_id, from_status=models.SaleStatus.DRAFT, to_status=models.SaleStatus.CONFIRMED
        ):
            self.session.rollback()
            self.session.refresh(sale)
            if sale.status == models.SaleStatus.CONFIRMED:
                return SaleRead.model_validate(sale, from_attributes=True)
            raise ValueError("Можно подтвердить только черновик продажи")

        try:
            for item in sale.items:
                if not item.product_id:
                    continue
                if not self.inventory_repo.try_decrease_stock_doc(item.product_id, item.quantity):
                    raise ValueError(
                        f"Недостаточно остатка для товара {item.sku_snapshot or item.product_name_snapshot}"
                    )
                self.inventory_repo.add_movement(
                    product_id=item.product_id,
                    movement_type=models.MovementType.OUTBOUND,
                    quantity=item.quantity,
                    unit=item.unit,
                    source="sale",
                    comment=f"Sale {sale.sale_number}",
                    created_by=sale.created_by,
                )
        except Exception:
            self.session.rollback()
            raise

        self.session.commit()
        self.session.refresh(sale)
        return SaleRead.model_validate(sale, from_attributes=True)

    def cancel(self, sale_id: int) -> SaleRead:
        """Cancel a confirmed sale and return its stock, atomically."""
        sale = self.repo.get(sale_id)
        if not sale:
            raise ValueError("Sale not found")

        if not self.repo.transition_status(
            sale_id, from_status=models.SaleStatus.CONFIRMED, to_status=models.SaleStatus.CANCELLED
        ):
            self.session.rollback()
            self.session.refresh(sale)
            if sale.status == models.SaleStatus.CANCELLED:
                return SaleRead.model_validate(sale, from_attributes=True)
            raise ValueError("Можно отменить только подтвержденную продажу")

        try:
            for item in sale.items:
                if not item.product_id:
                    continue
                if not self.inventory_repo.increase_stock_doc(item.product_id, item.quantity):
                    raise ValueError(
                        f"Не найден inventory для товара {item.sku_snapshot or item.product_name_snapshot}"
                    )
                self.inventory_repo.add_movement(
                    product_id=item.product_id,
                    movement_type=models.MovementType.INBOUND,
                    quantity=item.quantity,
                    unit=item.unit,
                    source="sale_cancel",
                    comment=f"Cancel sale {sale.sale_number}",
                    created_by=sale.created_by,
                )
        except Exception:
            self.session.rollback()
            raise

        self.session.commit()
        self.session.refresh(sale)
        return SaleRead.model_validate(sale, from_attributes=True)

    def get(self, sale_id: int) -> SaleRead | None:
        sale = self.repo.get(sale_id)
        if sale:
            return SaleRead.model_validate(sale, from_attributes=True)
        return None

    def list(self, offset: int = 0, limit: int = 100) -> Sequence[SaleRead]:
        sales = self.repo.list(offset=offset, limit=limit)
        return [SaleRead.model_validate(s, from_attributes=True) for s in sales]
