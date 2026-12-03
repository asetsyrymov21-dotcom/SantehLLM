---
paths:
  - "app/services/sales.py"
  - "app/services/inventory.py"
  - "app/repositories/sale.py"
  - "app/repositories/inventory.py"
  - "app/schemas/sale.py"
  - "app/api/sales.py"
---

# Продажи и остатки

- unit_price и line_total пересчитывает сервер по товару из базы; total_amount с клиента игнорируется.
- quantity > 0 (Field(gt=0)).
- SaleCreate не принимает status и created_by: новая продажа всегда draft.
- confirm/cancel атомарно: UPDATE sales SET status=... WHERE id=:id AND status=:ожидаемый, списание — UPDATE inventory SET stock_doc = stock_doc - :q WHERE product_id=:p AND stock_doc >= :q.
- Любое изменение остатка — с записью в movements.
