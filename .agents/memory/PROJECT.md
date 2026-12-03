# Project

Telezon-S3 is a Python service that exposes a limited S3-compatible HTTP API and stores object bytes through Telegram. MongoDB stores users, buckets, and object metadata.

## Stack and layout

- Python 3.12+, FastAPI, Pydantic 2, Motor/MongoDB, Pyrogram or python-telegram-bot.
- `app/s3/`: S3 routes and AWS Signature V4 verification.
- `app/api/`: authentication and administrative API under `/api/v1`.
- `app/crud/`, `app/models/`, `app/db/`: persistence queries, Pydantic models, and MongoDB connection.
- `app/storage/telegram/`: Telegram-backed storage adapters. The configured adapter in `app/storage/__init__.py` is `TelegramAccountStorage`.
- Root scripts provide sample upload/download clients and Telegram storage setup.

## Run and maintain

- Install dependencies: `poetry install`.
- Development: `make dev` (starts the development compose services and FastAPI dev server).
- Run: `make run` (starts compose services and FastAPI).
- Format: `make format` (`ruff format app/`).
- Swagger UI is served at `/docs`.

Configuration is loaded from `.env`; see `.env.example` and `app/core/config.py`. Required values are read at import time.
