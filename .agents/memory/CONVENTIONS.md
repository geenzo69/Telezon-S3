# Conventions

- FastAPI S3 routes are declared in `app/s3/__init__.py` and mounted at the root; administrative REST endpoints use `/api/v1`.
- MongoDB access is separated into `app/crud/`; Pydantic models live in `app/models/`.
- Storage implementations follow the async `Storage` interface in `app/storage/storage.py`; the selected adapter is wired through `app/storage/__init__.py`.
- Environment settings are loaded from `.env` by `app/core/config.py` and consumed as module-level constants.
- `make format` runs Ruff's formatter over `app/`.
