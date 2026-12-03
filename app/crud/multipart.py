from datetime import datetime, timezone
from uuid import uuid4

from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import DATABASE_NAME

COLLECTION = "multipart_uploads"


async def crud_create_multipart_upload(
    db: AsyncIOMotorClient,
    bucket_name: str,
    path: str,
    content_type: str,
    encrypted: bool = False,
    public_read: bool = False,
    metadata: dict[str, str] | None = None,
    tags: dict[str, str] | None = None,
) -> str:
    upload_id = uuid4().hex
    await db[DATABASE_NAME][COLLECTION].insert_one(
        {
            "upload_id": upload_id,
            "bucket_name": bucket_name,
            "path": path,
            "content_type": content_type,
            "encrypted": encrypted,
            "public_read": public_read,
            "metadata": metadata or {},
            "tags": tags or {},
            "created_at": datetime.now(timezone.utc),
            "parts": [],
        }
    )

    return upload_id


async def crud_get_multipart_upload(
    db: AsyncIOMotorClient, bucket_name: str, path: str, upload_id: str
):
    return await db[DATABASE_NAME][COLLECTION].find_one(
        {"upload_id": upload_id, "bucket_name": bucket_name, "path": path}
    )


async def crud_list_multipart_uploads(db: AsyncIOMotorClient, bucket_name: str):
    uploads = []
    cursor = (
        db[DATABASE_NAME][COLLECTION].find({"bucket_name": bucket_name}).sort("path", 1)
    )

    async for upload in cursor:
        uploads.append(upload)

    return uploads


async def crud_save_multipart_part(
    db: AsyncIOMotorClient,
    upload: dict,
    part_number: int,
    file_id: str,
    etag: str,
    size: int,
):
    parts = [
        part for part in upload.get("parts", []) if part["part_number"] != part_number
    ]
    parts.append(
        {
            "part_number": part_number,
            "file_id": file_id,
            "etag": etag,
            "size": size,
            "last_modified": datetime.now(timezone.utc),
        }
    )
    await db[DATABASE_NAME][COLLECTION].update_one(
        {"_id": upload["_id"]}, {"$set": {"parts": parts}}
    )


async def crud_delete_multipart_upload(
    db: AsyncIOMotorClient, upload_id: str, bucket_name: str
):
    await db[DATABASE_NAME][COLLECTION].delete_one(
        {"upload_id": upload_id, "bucket_name": bucket_name}
    )
