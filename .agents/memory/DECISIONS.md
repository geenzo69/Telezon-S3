# Decisions

No project-level architectural decision was confirmed during the S3 API audit on 2026-12-03. Append dated entries here only when a decision and its rationale are verified with the user or repository history.

- 2026-12-03: Implement the common S3 data-plane routes on the existing MongoDB and Telegram storage contracts. Multipart parts are staged as Telegram documents and assembled at completion because `Storage` exposes only whole-file put/get operations; this keeps the storage abstraction unchanged but limits very large multipart uploads.
