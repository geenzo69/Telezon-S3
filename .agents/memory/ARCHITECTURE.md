# Architecture

`app/main.py` creates the FastAPI app, connects and closes MongoDB in lifespan, and registers the application API, the static `/panel` page, and the root S3 router in that order. The panel path must precede S3 routes so it is not interpreted as a bucket path.

- The S3 router from `app/s3/` is mounted at the root. It declares bucket listing/create/head/delete, ListObjectsV2, object put/get/head/delete/copy, DeleteObjects, and multipart upload routes.
- The application API from `app/api/` is mounted under `/api` before the catch-all S3 routes, so authentication and administrative endpoints retain precedence over S3 path-style matches.

S3 routes resolve request credentials to a user and verify AWS Signature V4 in `app/s3/utils.py` and `app/s3/awssig/`. Bucket and object operations use the existing MongoDB collections through CRUD functions. Object bytes are stored through the Telegram adapter; object metadata including size, content type, timestamps, and ETag is stored in MongoDB. Multipart upload state and part metadata are stored in the `multipart_uploads` collection; completed parts are assembled and uploaded as one Telegram document.

The configured storage singleton is `TelegramAccountStorage`, which uses Pyrogram to send documents to the configured channel and download them by Telegram file ID. A bot-based adapter also exists.

MongoDB is accessed through Motor. CRUD modules own collection queries; Pydantic models describe API and persisted data.

The English admin panel uses `app/panel.html` for markup, `app/static/panel.css` for styles, and `app/static/panel.js` for client behavior. FastAPI serves the page at `/panel` and mounts the assets under `/panel-assets` before the root S3 router. JWT-authenticated management endpoints under `/api/v1/panel` handle buckets, folder prefix markers, and object operations. Object-level properties in MongoDB include the two read modes (`Private` and `Public read`), user metadata, and tags. S3 GET and HEAD allow anonymous access only when `public_read` is set. Copy and move transfer stored bytes and preserve these properties; encrypted objects are decrypted with the source bucket/key identity and re-encrypted for the destination identity. The browser panel provides bulk download/move/delete by issuing the existing object endpoints sequentially. Image thumbnails use the authenticated panel download route and load when they approach the viewport. Optional object encryption is implemented in `app/util/object_encryption.py` with AES-256-GCM; MongoDB stores an encryption flag while the ciphertext envelope is stored through Telegram. The encryption key comes from `FILE_ENCRYPTION_KEY` and is not persisted in MongoDB.
