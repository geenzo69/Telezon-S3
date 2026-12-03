# Decisions

No project-level architectural decision was confirmed during the S3 API audit on 2026-12-03. Append dated entries here only when a decision and its rationale are verified with the user or repository history.

- 2026-12-03: Implement the common S3 data-plane routes on the existing MongoDB and Telegram storage contracts. Multipart parts are staged as Telegram documents and assembled at completion because `Storage` exposes only whole-file put/get operations; this keeps the storage abstraction unchanged but limits very large multipart uploads.
- 2026-12-03: Add a JWT-admin-only storage panel at `/panel` with safe bucket/object management endpoints under `/api/v1/panel`; do not return Telegram file references to the panel. Keep encryption optional and use AES-256-GCM with a 32-byte key from `FILE_ENCRYPTION_KEY`, leaving the key outside MongoDB. Bind ciphertext authentication to bucket and object key so moving/copying encrypted content must decrypt and encrypt again.
- 2026-12-03: Keep panel object read access to exactly `Private` and `Public read`; do not add per-user grants. Store the mode with object metadata and allow anonymous S3 GET/HEAD only for public-read objects. Represent folders as S3 prefix marker objects, and keep metadata and tags alongside each object's MongoDB record.
- 2026-12-03: Keep the panel's teal palette and existing operations while improving density and touch layouts: make Download the row's primary action, move destructive actions into confirmed menus, support bulk selection, and provide responsive cards and an explicit/system dark theme.
