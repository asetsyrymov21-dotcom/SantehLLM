---
paths:
  - "app/bot/**"
---

# Бот SantehLLM

- Бот только для сотрудников: middleware со списком TELEGRAM_ALLOWED_IDS (env) на Dispatcher.
- Импорт остатков и каталога — только is_admin_user(); кнопку «Импорт остатков» показывать только админам.
- sale_confirm:<id>, inv:<id> — проверять, что продажа создана этим пользователем и в нужном статусе.
- Файлы: не больше 50 МБ для обычных пользователей, скачивать на диск.
- В карточке товара (handlers/product.py) — html.escape для name, sku, brand.
