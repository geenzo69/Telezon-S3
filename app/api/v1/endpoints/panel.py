import hashlib

from cryptography.exceptions import InvalidTag
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, Field
from starlette.responses import Response

from app.api.auth.utils import check_role_admin
from app.core.token import get_current_user
from app.crud.blob import (
    crud_delete_blob_by_key,
    crud_get_blob_by_key,
    crud_list_blobs_by_prefix,
    crud_update_blob_file_reference,
    crud_update_blob_properties,
    crud_upsert_s3_blob,
)
from app.crud.bucket import (
    crud_create_bucket,
    crud_delete_empty_bucket,
    crud_get_all_buckets,
    crud_get_bucket_by_name,
)
from app.crud.shortcuts import check_free_bucket_name
from app.db.mongodb import get_database
from app.models.blob import BlobInDb
from app.models.bucket import BucketFilterParams, BucketInCreate
from app.models.user import User
from app.storage import storage
from app.util.object_encryption import (
    EncryptionKeyError,
    decrypt_object,
    encrypt_object,
    is_encryption_configured,
)

router = APIRouter(prefix="/panel", tags=["Admin panel"])


class FolderCreate(BaseModel):
    bucket_name: str
    path: str


class ObjectProperties(BaseModel):
    public_read: bool = False
    metadata: dict[str, str] = Field(default_factory=dict)
    tags: dict[str, str] = Field(default_factory=dict)


class ObjectTransfer(BaseModel):
    source_bucket: str = Field(min_length=1)
    source_path: str = Field(min_length=1)
    destination_bucket: str = Field(min_length=1)
    destination_path: str = Field(min_length=1)


@router.get("/config")
async def get_panel_config(current_user: User = Depends(get_current_user)):
    check_role_admin(current_user)

    return {"encryption_enabled": is_encryption_configured()}


@router.get("/buckets")
async def get_panel_buckets(
    db: AsyncIOMotorClient = Depends(get_database),
    current_user: User = Depends(get_current_user),
):
    check_role_admin(current_user)
    buckets = await crud_get_all_buckets(db, BucketFilterParams(limit=1000))

    return [
        {
            "name": bucket.name,
            "owner": bucket.owner.username,
            "size": bucket.size,
            "created_at": bucket.created_at,
        }
        for bucket in buckets
    ]


@router.post("/buckets", status_code=201)
async def create_panel_bucket(
    bucket: BucketInCreate,
    db: AsyncIOMotorClient = Depends(get_database),
    current_user: User = Depends(get_current_user),
):
    check_role_admin(current_user)
    await check_free_bucket_name(db, bucket.name)
    created_bucket = await crud_create_bucket(db, bucket, current_user)

    return {"name": created_bucket.name}


@router.delete("/buckets/{bucket_name}", status_code=204)
async def delete_panel_bucket(
    bucket_name: str,
    db: AsyncIOMotorClient = Depends(get_database),
    current_user: User = Depends(get_current_user),
):
    check_role_admin(current_user)
    result = await crud_delete_empty_bucket(db, bucket_name)

    if result == "missing":
        raise HTTPException(status_code=404, detail="Bucket not found")

    if result == "not_empty":
        raise HTTPException(status_code=409, detail="Bucket must be empty to delete")


@router.get("/objects")
async def get_panel_objects(
    bucket_name: str,
    prefix: str = Query(default=""),
    db: AsyncIOMotorClient = Depends(get_database),
    current_user: User = Depends(get_current_user),
):
    check_role_admin(current_user)
    bucket = await crud_get_bucket_by_name(db, bucket_name)

    if not bucket:
        raise HTTPException(status_code=404, detail="Bucket not found")

    blobs = await crud_list_blobs_by_prefix(db, bucket_name, prefix, limit=1000)

    return [
        {
            "path": blob.path,
            "size": blob.size,
            "content_type": blob.content_type,
            "etag": blob.etag,
            "updated_at": blob.updated_at,
            "encrypted": blob.encrypted,
            "public_read": blob.public_read,
            "metadata": blob.metadata,
            "tags": blob.tags,
        }
        for blob in blobs
    ]


@router.post("/objects", status_code=201)
async def upload_panel_object(
    bucket_name: str = Form(...),
    path: str = Form(...),
    encrypted: bool = Form(default=False),
    file: UploadFile = File(...),
    db: AsyncIOMotorClient = Depends(get_database),
    current_user: User = Depends(get_current_user),
):
    check_role_admin(current_user)
    bucket = await crud_get_bucket_by_name(db, bucket_name)

    if not bucket:
        raise HTTPException(status_code=404, detail="Bucket not found")

    if not path.strip():
        raise HTTPException(status_code=400, detail="Object key is required")

    body = await file.read()

    try:
        stored_body = encrypt_object(body, bucket_name, path) if encrypted else body
    except EncryptionKeyError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    file_id = await storage.put_file(stored_body, path)
    blob = BlobInDb(
        path=path,
        bucket_name=bucket_name,
        file=file_id,
        content_type=file.content_type or "application/octet-stream",
        size=len(body),
        etag=hashlib.md5(body, usedforsecurity=False).hexdigest(),
        encrypted=encrypted,
    )
    await crud_upsert_s3_blob(db, blob)

    return {"path": path, "size": len(body), "encrypted": encrypted}


@router.post("/folders", status_code=201)
async def create_panel_folder(
    folder: FolderCreate,
    db: AsyncIOMotorClient = Depends(get_database),
    current_user: User = Depends(get_current_user),
):
    check_role_admin(current_user)
    bucket = await crud_get_bucket_by_name(db, folder.bucket_name)

    if not bucket:
        raise HTTPException(status_code=404, detail="Bucket not found")

    path = folder.path.strip("/")

    if not path:
        raise HTTPException(status_code=400, detail="Folder name is required")

    path = f"{path}/"
    existing = await crud_get_blob_by_key(db, folder.bucket_name, path)

    if existing:
        raise HTTPException(status_code=409, detail="Folder already exists")

    file_id = await storage.put_file(b"", path)
    blob = BlobInDb(
        path=path,
        bucket_name=folder.bucket_name,
        file=file_id,
        content_type="application/x-directory",
        etag=hashlib.md5(b"", usedforsecurity=False).hexdigest(),
    )
    await crud_upsert_s3_blob(db, blob)

    return {"path": path}


@router.get("/objects/{bucket_name}/{path:path}")
async def download_panel_object(
    bucket_name: str,
    path: str,
    db: AsyncIOMotorClient = Depends(get_database),
    current_user: User = Depends(get_current_user),
):
    check_role_admin(current_user)
    blob = await crud_get_blob_by_key(db, bucket_name, path)

    if not blob:
        raise HTTPException(status_code=404, detail="Object not found")

    file, file_reference = await storage.get_file_with_reference(blob.file)

    if file_reference != blob.file:
        await crud_update_blob_file_reference(db, bucket_name, path, file_reference)

    body = file.read()

    if blob.encrypted:
        try:
            body = decrypt_object(body, bucket_name, path)
        except EncryptionKeyError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        except (InvalidTag, ValueError) as error:
            raise HTTPException(
                status_code=500, detail="Encrypted object could not be authenticated"
            ) from error

    return Response(body, media_type=blob.content_type)


@router.patch("/objects/{bucket_name}/{path:path}")
async def update_panel_object_properties(
    bucket_name: str,
    path: str,
    properties: ObjectProperties,
    db: AsyncIOMotorClient = Depends(get_database),
    current_user: User = Depends(get_current_user),
):
    check_role_admin(current_user)
    blob = await crud_get_blob_by_key(db, bucket_name, path)

    if not blob:
        raise HTTPException(status_code=404, detail="Object not found")

    metadata_size = sum(
        len(key.encode("utf-8")) + len(value.encode("utf-8"))
        for key, value in properties.metadata.items()
    )

    if metadata_size > 2048:
        raise HTTPException(status_code=422, detail="Metadata exceeds 2 KB")

    if len(properties.tags) > 10:
        raise HTTPException(
            status_code=422, detail="An object can have at most 10 tags"
        )

    if any(not key.strip() for key in (*properties.metadata, *properties.tags)):
        raise HTTPException(
            status_code=422, detail="Metadata and tag keys cannot be empty"
        )

    await crud_update_blob_properties(
        db,
        bucket_name,
        path,
        {
            "public_read": properties.public_read,
            "metadata": properties.metadata,
            "tags": properties.tags,
        },
    )

    return {
        "path": path,
        "public_read": properties.public_read,
        "metadata": properties.metadata,
        "tags": properties.tags,
    }


async def transfer_panel_object(
    transfer: ObjectTransfer,
    move: bool,
    db: AsyncIOMotorClient,
):
    transfer.source_bucket = transfer.source_bucket.strip()
    transfer.destination_bucket = transfer.destination_bucket.strip()

    if not transfer.source_path or not transfer.destination_path:
        raise HTTPException(status_code=422, detail="Object keys cannot be empty")

    source = await crud_get_blob_by_key(
        db, transfer.source_bucket, transfer.source_path
    )
    destination_bucket = await crud_get_bucket_by_name(db, transfer.destination_bucket)

    if not source:
        raise HTTPException(status_code=404, detail="Source object not found")

    if not destination_bucket:
        raise HTTPException(status_code=404, detail="Destination bucket not found")

    if (
        move
        and transfer.source_bucket == transfer.destination_bucket
        and transfer.source_path == transfer.destination_path
    ):
        raise HTTPException(
            status_code=400, detail="Source and destination are identical"
        )

    source_file, file_reference = await storage.get_file_with_reference(source.file)

    if file_reference != source.file:
        await crud_update_blob_file_reference(
            db, transfer.source_bucket, transfer.source_path, file_reference
        )

    body = source_file.read()

    if source.encrypted:
        try:
            body = decrypt_object(body, transfer.source_bucket, transfer.source_path)
            body = encrypt_object(
                body, transfer.destination_bucket, transfer.destination_path
            )
        except EncryptionKeyError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        except (InvalidTag, ValueError) as error:
            raise HTTPException(
                status_code=500, detail="Encrypted object could not be authenticated"
            ) from error

    file_id = await storage.put_file(body, transfer.destination_path)
    destination = BlobInDb(
        path=transfer.destination_path,
        bucket_name=transfer.destination_bucket,
        file=file_id,
        content_type=source.content_type,
        size=source.size,
        etag=source.etag,
        encrypted=source.encrypted,
        public_read=source.public_read,
        metadata=source.metadata,
        tags=source.tags,
    )
    await crud_upsert_s3_blob(db, destination)

    if move:
        await crud_delete_blob_by_key(db, transfer.source_bucket, transfer.source_path)

    return {"path": destination.path, "bucket_name": destination.bucket_name}


@router.post("/objects/copy", status_code=201)
async def copy_panel_object(
    transfer: ObjectTransfer,
    db: AsyncIOMotorClient = Depends(get_database),
    current_user: User = Depends(get_current_user),
):
    check_role_admin(current_user)

    return await transfer_panel_object(transfer, False, db)


@router.post("/objects/move", status_code=201)
async def move_panel_object(
    transfer: ObjectTransfer,
    db: AsyncIOMotorClient = Depends(get_database),
    current_user: User = Depends(get_current_user),
):
    check_role_admin(current_user)

    return await transfer_panel_object(transfer, True, db)


@router.delete("/objects/{bucket_name}/{path:path}", status_code=204)
async def delete_panel_object(
    bucket_name: str,
    path: str,
    db: AsyncIOMotorClient = Depends(get_database),
    current_user: User = Depends(get_current_user),
):
    check_role_admin(current_user)
    await crud_delete_blob_by_key(db, bucket_name, path)
