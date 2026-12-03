# Conventions

- FastAPI S3 routes are declared in `app/s3/__init__.py` and mounted at the root; administrative REST endpoints use `/api/v1`.
- MongoDB access is separated into `app/crud/`; Pydantic models live in `app/models/`.
- Storage implementations follow the async `Storage` interface in `app/storage/storage.py`; the selected adapter is wired through `app/storage/__init__.py`.
- Environment settings are loaded from `.env` by `app/core/config.py` and consumed as module-level constants.
- `make format` runs Ruff's formatter over `app/`.
- Admin panel API handlers live in `app/api/v1/endpoints/panel.py`, require the admin role, and return selected object metadata rather than the stored Telegram `file` reference. The static panel is `app/panel.html` and is served at `/panel` before the root S3 router.
- Optional object encryption helpers live in `app/util/object_encryption.py`. Encrypted object metadata uses `encrypted`; AES-GCM ciphertext envelopes are stored through the same storage adapter and decrypted for S3 or panel downloads.
- Panel folders are represented by zero-byte objects whose keys end in `/`; the browser derives child folders from object key prefixes. Object properties use `public_read` (false/private or true/public-read), `metadata`, and `tags` in MongoDB. The panel's Manage dialog edits only those two access modes and key/value pairs; copy/move endpoints preserve the properties and encryption flag.
- The panel keeps row actions in a native `details` menu, confirms destructive actions, and uses a checkbox selection toolbar for batch work. Upload progress uses `XMLHttpRequest.upload` because `fetch` does not report upload progress. The panel follows the OS color scheme unless a saved theme choice exists; mobile object rows use CSS card layout.
- Object metadata and tags are edited as repeatable Key/Value rows in the panel; the save action still sends the existing JSON dictionaries to the panel API.
- The panel loads pinned Lucide UMD icons from unpkg and calls `lucide.createIcons()` for both static and dynamically rendered rows. The visible refresh control reloads the selected bucket and current object prefix; object URLs are copied as path-style S3 URLs.
- Keep panel markup (`app/panel.html`), styles (`app/static/panel.css`), and browser behavior (`app/static/panel.js`) in separate files; FastAPI mounts the asset directory at `/panel-assets` before the S3 catch-all routes.
