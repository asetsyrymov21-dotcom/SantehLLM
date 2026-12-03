from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field

from app.db.models import SaleStatus, SourceType, DocumentStatus


class SaleItemCreate(BaseModel):
    """One sale line as sent by a client.

    For catalog items (product_id set) the server takes the price from the
    database; unit_price and line_total sent by the client are ignored.
    unit_price is only used for free-form lines without product_id.
    line_total is always recalculated on the server.
    """

    product_id: Optional[int] = None
    product_name_snapshot: str = Field(..., max_length=255)
    sku_snapshot: Optional[str] = Field(default=None, max_length=64)
    quantity: float = Field(..., gt=0, le=1_000_000)
    unit: Optional[str] = Field(default=None, max_length=32)
    unit_price: Optional[float] = Field(default=None, ge=0)
    line_total: Optional[float] = None  # ignored, kept for old clients


class SaleCreate(BaseModel):
    """New sale. It is always created as a draft.

    status, total_amount and created_by are deliberately not accepted from
    clients: status changes only via /confirm and /cancel, totals are
    calculated on the server. Unknown fields are ignored.
    """

    sale_number: str = Field(..., max_length=64)
    sale_date: datetime
    source_type: SourceType
    customer_name: Optional[str] = Field(default=None, max_length=255)
    currency: str = Field(..., max_length=3)
    raw_input_text: Optional[str] = None
    items: List[SaleItemCreate] = Field(..., min_length=1)


class SaleItemRead(BaseModel):
    id: int
    sale_id: int
    product_id: Optional[int]
    product_name_snapshot: str
    sku_snapshot: Optional[str]
    quantity: float
    unit: Optional[str]
    unit_price: float
    line_total: float

    model_config = {"from_attributes": True}


class SaleRead(BaseModel):
    id: int
    sale_number: str
    sale_date: datetime
    source_type: SourceType
    status: SaleStatus
    customer_name: Optional[str]
    total_amount: float
    currency: str
    raw_input_text: Optional[str]
    created_by: Optional[int]
    created_at: datetime
    items: List[SaleItemRead]

    model_config = {"from_attributes": True}


class DocumentRead(BaseModel):
    id: int
    document_type: str
    related_sale_id: Optional[int]
    document_number: str
    file_path: Optional[str]
    status: DocumentStatus
    created_at: datetime

    model_config = {"from_attributes": True}


__all__ = [
    "SaleItemCreate",
    "SaleCreate",
    "SaleRead",
    "SaleItemRead",
    "DocumentRead",
]
