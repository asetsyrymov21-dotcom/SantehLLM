"""Import of the 1C "Прейскурант" export with stock levels.

The file is a 1C price list filtered to items in stock. It has a few
header lines, then a table:

    Фото | Номенклатура | Артикул | Номенклатура остаток количество |
    Штрихкод | Крупный опт | Оптовая | Рекомендованная розничная | Итого

Products sit inside nested groups (outline levels): the level-2 group is the
supplier/brand ("CETUS TM", "SKL Group (ТМ IDDIS, MILARDO)"), the nearest
group above a product is its category.

One file gives the full picture: products are created or updated by SKU,
the main price is "Крупный опт", the other prices and the barcode go to
attributes_json, and stock_doc is set to the file's quantity. The export
lists only items with stock > 0, so products that came from an earlier
1C price list and are missing now get stock 0.
"""
from __future__ import annotations

import io
import logging
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any, Optional

import openpyxl
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import models
from app.repositories.inventory import InventoryRepository
from app.schemas.inventory import InventoryUpdate
from app.utils.sku_utils import normalize_sku

logger = logging.getLogger(__name__)

SOURCE = "1c_price_list"
MAX_ROWS = 50_000
MAX_UNCOMPRESSED_XML_BYTES = 100 * 1024 * 1024
HEADER_SCAN_ROWS = 40

COLUMN_KEYS = {
    "name": ("номенклатура",),
    "sku": ("артикул",),
    "qty": ("остаток",),
    "barcode": ("штрихкод",),
    "price_large_wholesale": ("крупный опт",),
    "price_wholesale": ("оптовая",),
    "price_retail": ("рекомендованная розничная", "розничная"),
}
REQUIRED = ("name", "sku", "qty", "price_large_wholesale")


class PriceListFormatError(ValueError):
    """The file is not a 1C price list this importer understands."""


@dataclass
class PriceListItem:
    sku: str
    name: str
    qty: float
    brand: str
    category: Optional[str]
    group_path: list[str]
    price_large_wholesale: Optional[float]
    price_wholesale: Optional[float]
    price_retail: Optional[float]
    barcode: Optional[str]
    row: int


@dataclass
class ParsedPriceList:
    items: list[PriceListItem]
    price_date: Optional[str] = None
    rows_scanned: int = 0
    skipped_no_sku: list[str] = field(default_factory=list)
    sku_conflicts: list[str] = field(default_factory=list)
    merged_duplicates: int = 0


@dataclass
class PriceListImportResult:
    filename: str
    price_date: Optional[str]
    rows_scanned: int
    products_in_file: int
    created: int = 0
    updated: int = 0
    stock_changed: int = 0
    stock_zeroed: int = 0
    merged_duplicates: int = 0
    skipped_no_sku: int = 0
    first_skipped_no_sku: list[str] = field(default_factory=list)
    sku_conflicts: list[str] = field(default_factory=list)
    brands: dict[str, int] = field(default_factory=dict)


# --- format detection -----------------------------------------------------


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def _header_mapping(cells: tuple) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, cell in enumerate(cells):
        text = _norm(cell)
        if not text:
            continue
        for key, needles in COLUMN_KEYS.items():
            if key in mapping:
                continue
            if key == "name":
                if text == "номенклатура":
                    mapping[key] = idx
            elif any(needle in text for needle in needles):
                mapping[key] = idx
    return mapping


def _check_uncompressed_size(file_bytes: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            total = sum(
                info.file_size
                for info in zf.infolist()
                if info.filename.startswith("xl/worksheets/")
                or info.filename == "xl/sharedStrings.xml"
            )
    except zipfile.BadZipFile as exc:
        raise PriceListFormatError("Файл не похож на .xlsx") from exc
    if total > MAX_UNCOMPRESSED_XML_BYTES:
        raise PriceListFormatError("Файл слишком большой")


def looks_like_onec_price_list(file_bytes: bytes) -> bool:
    """Cheap check: does the first sheet have the 1C price-list header?"""
    try:
        _check_uncompressed_size(file_bytes)
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    except Exception:
        return False
    try:
        ws = wb.worksheets[0]
        ws.reset_dimensions()
        for row in ws.iter_rows(max_row=HEADER_SCAN_ROWS, max_col=30, values_only=True):
            if all(key in _header_mapping(row) for key in REQUIRED):
                return True
        return False
    finally:
        wb.close()


# --- parsing --------------------------------------------------------------


def _to_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace(" ", "").replace(" ", "").replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def _clean_brand(group: Optional[str]) -> str:
    if not group:
        return "Без бренда"
    cleaned = re.sub(r"\s+(TM|ТМ)\b", "", str(group)).strip()
    return cleaned or "Без бренда"


def parse_onec_price_list(file_bytes: bytes) -> ParsedPriceList:
    _check_uncompressed_size(file_bytes)
    # Full (not read-only) mode: we need row outline levels for the groups.
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    try:
        ws = wb.worksheets[0]
        header_row = None
        mapping: dict[str, int] = {}
        price_date = None
        for r_idx, row in enumerate(
            ws.iter_rows(max_row=HEADER_SCAN_ROWS, max_col=30, values_only=True), start=1
        ):
            for cell in row:
                text = str(cell or "")
                if text.startswith("Дата прайса:"):
                    price_date = text.split(":", 1)[1].strip().split(" ")[0]
            mapping = _header_mapping(row)
            if all(key in mapping for key in REQUIRED):
                header_row = r_idx
                break
        if header_row is None:
            raise PriceListFormatError(
                "Не найдена шапка прайса 1С (Номенклатура, Артикул, остаток, Крупный опт)"
            )
        if ws.max_row - header_row > MAX_ROWS:
            raise PriceListFormatError(f"В прайсе больше {MAX_ROWS} строк")

        def cell(row: tuple, key: str) -> Any:
            idx = mapping.get(key)
            return row[idx] if idx is not None and idx < len(row) else None

        price_keys = [k for k in mapping if k.startswith("price_")]
        groups: dict[int, str] = {}
        parsed = ParsedPriceList(items=[], price_date=price_date)
        by_sku: dict[str, PriceListItem] = {}

        for r_idx, row in enumerate(
            ws.iter_rows(min_row=header_row + 1, max_col=30, values_only=True),
            start=header_row + 1,
        ):
            name = cell(row, "name")
            if name is None or str(name).strip() == "":
                continue
            name = str(name).strip()
            if name.lower() == "итого":
                break
            parsed.rows_scanned += 1
            level = ws.row_dimensions[r_idx].outlineLevel or 0
            raw_sku = cell(row, "sku")
            qty = _to_float(cell(row, "qty"))
            prices = {k: _to_float(cell(row, k)) for k in price_keys}
            is_product = (
                raw_sku not in (None, "")
                or qty is not None
                or any(v is not None for v in prices.values())
            )
            if not is_product:
                groups[level] = name
                for deeper in [lvl for lvl in groups if lvl > level]:
                    del groups[deeper]
                continue

            # 1C may put a row with the product's own name above its stock
            # lines (one per warehouse/series): that is not a category.
            path = [
                groups[lvl]
                for lvl in sorted(groups)
                if lvl < level and _norm(groups[lvl]) != _norm(name)
            ]
            sku_text = str(raw_sku).strip() if raw_sku is not None else ""
            key = normalize_sku(sku_text) if sku_text else None
            if not key:
                parsed.skipped_no_sku.append(name)
                continue

            barcode = cell(row, "barcode")
            item = PriceListItem(
                sku=sku_text[:64],
                name=name[:255],
                qty=qty or 0.0,
                brand=_clean_brand(path[1] if len(path) > 1 else (path[0] if path else None)),
                category=path[-1][:255] if path else None,
                group_path=path,
                price_large_wholesale=prices.get("price_large_wholesale"),
                price_wholesale=prices.get("price_wholesale"),
                price_retail=prices.get("price_retail"),
                barcode=str(barcode).strip() if barcode not in (None, "") else None,
                row=r_idx,
            )

            existing = by_sku.get(key)
            if existing is None:
                by_sku[key] = item
                parsed.items.append(item)
            elif _norm(existing.name) == _norm(item.name):
                # Same item listed twice (e.g. two warehouses): add up stock.
                existing.qty += item.qty
                existing.barcode = existing.barcode or item.barcode
                parsed.merged_duplicates += 1
            else:
                parsed.sku_conflicts.append(
                    f"{sku_text}: «{existing.name}» (строка {existing.row}) и «{name}» (строка {r_idx})"
                )
        return parsed
    finally:
        wb.close()


# --- import ---------------------------------------------------------------


def import_onec_price_list(
    session: Session, file_bytes: bytes, filename: str
) -> PriceListImportResult:
    parsed = parse_onec_price_list(file_bytes)
    result = PriceListImportResult(
        filename=filename,
        price_date=parsed.price_date,
        rows_scanned=parsed.rows_scanned,
        products_in_file=len(parsed.items),
        merged_duplicates=parsed.merged_duplicates,
        skipped_no_sku=len(parsed.skipped_no_sku),
        first_skipped_no_sku=parsed.skipped_no_sku[:10],
        sku_conflicts=parsed.sku_conflicts,
    )

    products = session.scalars(select(models.Product)).all()
    by_key: dict[str, models.Product] = {}
    for product in products:
        key = normalize_sku(product.sku)
        if key and key not in by_key:
            by_key[key] = product

    inventory_repo = InventoryRepository(session)
    seen_ids: set[int] = set()

    for item in parsed.items:
        key = normalize_sku(item.sku)
        product = by_key.get(key)
        attrs_update = {
            "source": SOURCE,
            "price_type": "Крупный опт",
            "prices": {
                "large_wholesale": item.price_large_wholesale,
                "wholesale": item.price_wholesale,
                "retail": item.price_retail,
            },
            "barcode": item.barcode,
            "group_path": item.group_path,
        }
        if product is None:
            product = models.Product(
                sku=item.sku,
                name=item.name,
                brand=item.brand[:255],
                category=item.category,
                unit="шт",
                price=item.price_large_wholesale,
                currency="KZT",
                attributes_json=attrs_update,
                is_active=True,
            )
            session.add(product)
            session.flush()
            by_key[key] = product
            result.created += 1
        else:
            product.name = item.name
            product.brand = item.brand[:255]
            product.category = item.category
            if item.price_large_wholesale is not None:
                product.price = item.price_large_wholesale
                product.currency = "KZT"
            product.attributes_json = {**(product.attributes_json or {}), **attrs_update}
            product.is_active = True
            session.add(product)
            result.updated += 1
        seen_ids.add(product.id)
        result.brands[product.brand] = result.brands.get(product.brand, 0) + 1

        if _set_stock(inventory_repo, product.id, item.qty, filename):
            result.stock_changed += 1

    # The export lists only items in stock: earlier 1C items missing now are at 0.
    for product in products:
        if product.id in seen_ids:
            continue
        if (product.attributes_json or {}).get("source") != SOURCE:
            continue
        if _set_stock(inventory_repo, product.id, 0.0, filename):
            result.stock_zeroed += 1

    session.flush()
    return result


def _set_stock(repo: InventoryRepository, product_id: int, qty: float, filename: str) -> bool:
    inventory = repo.get_by_product_id(product_id)
    old = float(inventory.stock_doc) if inventory else 0.0
    if inventory is not None and old == float(qty):
        return False
    repo.upsert(product_id, InventoryUpdate(stock_doc=float(qty)))
    delta = float(qty) - old
    if delta:
        repo.add_movement(
            product_id=product_id,
            movement_type=models.MovementType.ADJUST,
            quantity=delta,
            unit="pcs",
            source=SOURCE,
            comment=f"1C price list import: {filename[:200]}",
            created_by=None,
        )
    return True
