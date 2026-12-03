# Pitfalls

- Do not count `/api/v1/buckets` or `/api/v1/blobs` as S3 wire-protocol endpoints; they are application administration routes.
- The S3 implementation is still partial: bucket configuration, versioning, ACL/policy, and other advanced APIs are absent. Do not call the whole service fully S3-compatible.
- Mount the `/api` router before S3 catch-all routes such as `/{bucket_name}/{path:path}`; otherwise admin/auth requests can be handled as S3 bucket/object requests and return `NoSuchBucket`.
- OAuth bearer tokens from `/api/auth/login` authorize `/api/v1` administration endpoints; S3 wire endpoints such as `GET /` require AWS Signature V4 credentials. A 403 from S3 ListBuckets is expected when using only the Swagger OAuth token.
- Multipart completion assembles all parts in memory and then sends one Telegram document because the storage interface only supports whole-file put/get. Large multipart objects can exceed process memory or Telegram limits.
- The CRUD functions for the existing administrative blob API have different behavior from the S3-specific get/list/upsert/delete helpers; keep S3 keys scoped by both bucket name and object path.
- Starlette normalizes request header names to lowercase, while the existing SigV4 verifier reads `X-Amz-Date` with uppercase letters. Preserve the explicit uppercase alias in `app/s3/utils.py` or valid boto3 requests will be rejected.
- Boto3 `ListBuckets` was verified against the local server and MongoDB on 2026-12-03; this does not establish compatibility for every S3 operation or Telegram data transfer.
