# Santeh Inventory

Учёт сантехники: FastAPI (REST) + aiogram (Telegram-бот) + PostgreSQL/pgvector + OpenAI (LLM, эмбеддинги, RAG).

## Где что лежит
- Путь к файлу неизвестен → читай project_map.md. Известен → иди сразу к файлу.
- Добавил, переименовал или удалил файл → обнови project_map.md.

```
app/api/          HTTP-роутеры (регистрация в app/api/routes.py)
app/bot/          Telegram-бот: handlers/, keyboards.py, config.py
app/services/     бизнес-логика (pdf/, product_import/, stock_import/, request_check/)
app/repositories/ только запросы к БД
app/db/           ORM-модели, сессии; миграции — alembic/versions/
app/rag/          RAG-поиск
app/core/config.py  env-переменные (+ .env.example)
```

## Команды
- Локально: docker compose up -d
- Миграции: docker compose run --rm migrate
- Тесты: DATABASE_URL=postgresql+psycopg2://postgres@db:5432/santeh python -m pytest tests
- Прод: docker-compose.vps.yml, деплой — push в main (GitHub Actions)

## Особые правила
Подгружаются сами из .claude/rules/ при работе с ботом, продажами и БД.
