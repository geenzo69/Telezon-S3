# Architecture

`app/main.py` creates the FastAPI app, connects and closes MongoDB in lifespan, and registers two router trees:

- The S3 router from `app/s3/` is mounted at the root. It declares bucket listing/create/head/delete, ListObjectsV2, object put/get/head/delete/copy, DeleteObjects, and multipart upload routes.
- The application API from `app/api/` is mounted under `/api` before the catch-all S3 routes, so authentication and administrative endpoints retain precedence over S3 path-style matches.

S3 routes resolve request credentials to a user and verify AWS Signature V4 in `app/s3/utils.py` and `app/s3/awssig/`. Bucket and object operations use the existing MongoDB collections through CRUD functions. Object bytes are stored through the Telegram adapter; object metadata including size, content type, timestamps, and ETag is stored in MongoDB. Multipart upload state and part metadata are stored in the `multipart_uploads` collection; completed parts are assembled and uploaded as one Telegram document.

The configured storage singleton is `TelegramAccountStorage`, which uses Pyrogram to send documents to the configured channel and download them by Telegram file ID. A bot-based adapter also exists.

MongoDB is accessed through Motor. CRUD modules own collection queries; Pydantic models describe API and persisted data.
