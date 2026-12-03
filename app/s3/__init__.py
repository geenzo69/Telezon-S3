import base64
import hashlib
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import parse_qsl, unquote

from fastapi import APIRouter, Depends, Query
from cryptography.exceptions import InvalidTag
from motor.motor_asyncio import AsyncIOMotorClient
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse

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
    crud_get_bucket_by_name,
    crud_get_buckets_by_owner,
)
from app.crud.multipart import (
    crud_create_multipart_upload,
    crud_delete_multipart_upload,
    crud_get_multipart_upload,
    crud_list_multipart_uploads,
    crud_save_multipart_part,
)
from app.db.mongodb import get_database
from app.models.blob import BlobInDb
from app.models.bucket import BucketInCreate
from app.s3.utils import aws_sig_verify, get_request_user
from app.storage import storage
from app.util.object_encryption import (
    EncryptionKeyError,
    decrypt_object,
    encrypt_object,
    get_encryption_key,
)

router = APIRouter(tags=["S3"])
S3_XMLNS = "http://s3.amazonaws.com/doc/2006-03-01/"


def xml_response(root: ET.Element, status_code: int = 200) -> Response:
    body = ET.tostring(root, encoding="utf-8", xml_declaration=True)

    return Response(
        body,
        status_code=status_code,
        media_type="application/xml",
    )


def s3_error(code: str, message: str, status_code: int, resource: str) -> Response:
    root = ET.Element("Error")
    ET.SubElement(root, "Code").text = code
    ET.SubElement(root, "Message").text = message
    ET.SubElement(root, "Resource").text = resource

    return xml_response(root, status_code)


def get_requested_encryption(request: Request):
    algorithm = request.headers.get("x-amz-server-side-encryption")

    if algorithm is None:
        return False, None

    if algorithm != "AES256":
        return False, s3_error(
            "InvalidArgument",
            "Only AES256 server-side encryption is supported",
            400,
            request.url.path,
        )

    try:
        get_encryption_key()
    except EncryptionKeyError:
        return False, s3_error(
            "InvalidRequest",
            "Server-side encryption is not configured",
            400,
            request.url.path,
        )

    return True, None


def get_request_metadata(request: Request) -> dict[str, str]:
    return {
        name.removeprefix("x-amz-meta-").lower(): value
        for name, value in request.headers.items()
        if name.startswith("x-amz-meta-")
    }


def get_request_tags(request: Request):
    try:
        tags = dict(
            parse_qsl(
                request.headers.get("x-amz-tagging", ""),
                keep_blank_values=True,
                strict_parsing=True,
            )
        )
    except ValueError:
        return None, s3_error(
            "InvalidTag", "The object tags are invalid", 400, request.url.path
        )

    if len(tags) > 10 or any(not key for key in tags):
        return None, s3_error(
            "InvalidTag",
            "An object can have at most 10 non-empty tags",
            400,
            request.url.path,
        )

    return tags, None


def object_tagging_response(tags: dict[str, str]) -> Response:
    root = ET.Element("Tagging", xmlns=S3_XMLNS)
    tag_set = ET.SubElement(root, "TagSet")

    for key, value in (tags or {}).items():
        item = ET.SubElement(tag_set, "Tag")
        ET.SubElement(item, "Key").text = key
        ET.SubElement(item, "Value").text = value

    return xml_response(root)


def parse_object_tagging(body: bytes, request: Request):
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None, s3_error(
            "MalformedXML", "The tagging XML is malformed", 400, request.url.path
        )

    tags = {}

    for item in root.findall(".//{*}Tag"):
        key = item.findtext("{*}Key", "")
        value = item.findtext("{*}Value", "")

        if not key or key in tags:
            return None, s3_error(
                "InvalidTag",
                "Tag keys must be unique and non-empty",
                400,
                request.url.path,
            )

        tags[key] = value

    if len(tags) > 10:
        return None, s3_error(
            "InvalidTag", "An object can have at most 10 tags", 400, request.url.path
        )

    return tags, None


async def get_authorized_object(db, bucket_name: str, path: str, request: Request):
    bucket = await crud_get_bucket_by_name(db, bucket_name)

    if not bucket:
        return None, s3_error(
            "NoSuchBucket", "The specified bucket does not exist", 404, request.url.path
        )

    blob = await crud_get_blob_by_key(db, bucket_name, path)

    if not blob:
        return None, s3_error(
            "NoSuchKey", "The specified key does not exist", 404, request.url.path
        )

    user = await get_request_user(db, request)
    if user and await aws_sig_verify(user, request):
        if user.username == bucket.owner.username:
            return blob, None

    if blob.public_read:
        return blob, None

    return None, s3_error("AccessDenied", "Access Denied", 403, request.url.path)


def get_requested_acl(request: Request):
    acl = request.headers.get("x-amz-acl", "private")

    if acl not in {"private", "public-read"}:
        return None, s3_error(
            "InvalidArgument",
            "Only private and public-read object permissions are supported",
            400,
            request.url.path,
        )

    return acl == "public-read", None


def validate_object_metadata(metadata: dict[str, str], request: Request):
    size = sum(
        len(key.encode("utf-8")) + len(value.encode("utf-8"))
        for key, value in metadata.items()
    )

    if size > 2048:
        return s3_error(
            "InvalidArgument", "Object metadata exceeds 2 KB", 400, request.url.path
        )

    if any(
        not key or "\r" in value or "\n" in value for key, value in metadata.items()
    ):
        return s3_error(
            "InvalidArgument", "Object metadata is invalid", 400, request.url.path
        )

    return None


def format_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


async def get_authorized_bucket(db, bucket_name: str, request: Request):
    bucket = await crud_get_bucket_by_name(db, bucket_name)

    if not bucket:
        return None, s3_error(
            "NoSuchBucket", "The specified bucket does not exist", 404, request.url.path
        )

    if not await aws_sig_verify(bucket.owner, request):
        return None, s3_error("AccessDenied", "Access Denied", 403, request.url.path)

    return bucket, None


@router.get("/")
async def list_buckets(
    request: Request,
    db: AsyncIOMotorClient = Depends(get_database),
):
    user = await get_request_user(db, request)

    if not user or not await aws_sig_verify(user, request):
        return s3_error("AccessDenied", "Access Denied", 403, "/")

    buckets = await crud_get_buckets_by_owner(db, user.username)
    root = ET.Element("ListAllMyBucketsResult", xmlns=S3_XMLNS)
    owner = ET.SubElement(root, "Owner")
    ET.SubElement(owner, "ID").text = user.username
    ET.SubElement(owner, "DisplayName").text = user.username
    bucket_list = ET.SubElement(root, "Buckets")

    for bucket in buckets:
        item = ET.SubElement(bucket_list, "Bucket")
        ET.SubElement(item, "Name").text = bucket.name
        ET.SubElement(item, "CreationDate").text = format_timestamp(bucket.created_at)

    return xml_response(root)


@router.put("/{bucket_name}")
async def create_bucket(
    request: Request,
    bucket_name: str,
    db: AsyncIOMotorClient = Depends(get_database),
):
    user = await get_request_user(db, request)

    if not user or not await aws_sig_verify(user, request):
        return s3_error("AccessDenied", "Access Denied", 403, request.url.path)

    if len(bucket_name) < 3 or len(bucket_name) > 63:
        return s3_error(
            "InvalidBucketName",
            "The specified bucket is not valid",
            400,
            request.url.path,
        )

    existing_bucket = await crud_get_bucket_by_name(db, bucket_name)

    if existing_bucket:
        if existing_bucket.owner.username == user.username:
            return Response(status_code=200, headers={"Location": f"/{bucket_name}"})

        return s3_error(
            "BucketAlreadyExists",
            "The requested bucket name is not available",
            409,
            request.url.path,
        )

    await crud_create_bucket(db, BucketInCreate(name=bucket_name), user)

    return Response(status_code=200, headers={"Location": f"/{bucket_name}"})


@router.head("/{bucket_name}")
async def head_bucket(
    request: Request,
    bucket_name: str,
    db: AsyncIOMotorClient = Depends(get_database),
):
    _, error = await get_authorized_bucket(db, bucket_name, request)

    if error:
        return Response(status_code=error.status_code)

    return Response(status_code=200)


@router.delete("/{bucket_name}")
async def delete_bucket(
    request: Request,
    bucket_name: str,
    db: AsyncIOMotorClient = Depends(get_database),
):
    _, error = await get_authorized_bucket(db, bucket_name, request)

    if error:
        return error

    result = await crud_delete_empty_bucket(db, bucket_name)

    if result == "missing":
        return s3_error(
            "NoSuchBucket", "The specified bucket does not exist", 404, request.url.path
        )

    if result == "not_empty":
        return s3_error(
            "BucketNotEmpty",
            "The bucket you tried to delete is not empty",
            409,
            request.url.path,
        )

    return Response(status_code=204)


@router.get("/{bucket_name}/")
@router.get("/{bucket_name}")
async def list_objects(
    request: Request,
    bucket_name: str,
    prefix: str = "",
    delimiter: str = "",
    max_keys: int = Query(default=1000, alias="max-keys", ge=0, le=1000),
    continuation_token: str = Query(default="", alias="continuation-token"),
    start_after: str = Query(default="", alias="start-after"),
    db: AsyncIOMotorClient = Depends(get_database),
):
    bucket, error = await get_authorized_bucket(db, bucket_name, request)

    if error:
        return error

    if "location" in request.query_params:
        root = ET.Element("LocationConstraint", xmlns=S3_XMLNS)

        return xml_response(root)

    if "uploads" in request.query_params:
        uploads = await crud_list_multipart_uploads(db, bucket_name)
        root = ET.Element("ListMultipartUploadsResult", xmlns=S3_XMLNS)
        ET.SubElement(root, "Bucket").text = bucket_name
        ET.SubElement(root, "KeyMarker").text = request.query_params.get(
            "key-marker", ""
        )
        ET.SubElement(root, "UploadIdMarker").text = request.query_params.get(
            "upload-id-marker", ""
        )
        ET.SubElement(root, "MaxUploads").text = "1000"
        ET.SubElement(root, "IsTruncated").text = "false"

        for upload in uploads[:1000]:
            item = ET.SubElement(root, "Upload")
            ET.SubElement(item, "Key").text = upload["path"]
            ET.SubElement(item, "UploadId").text = upload["upload_id"]
            ET.SubElement(item, "Initiated").text = format_timestamp(
                upload["created_at"]
            )
            ET.SubElement(item, "StorageClass").text = "STANDARD"

        return xml_response(root)

    if request.query_params.get("list-type") not in (None, "2"):
        return s3_error(
            "InvalidArgument", "Only ListObjectsV2 is supported", 400, request.url.path
        )

    if continuation_token:
        try:
            start_after = base64.urlsafe_b64decode(continuation_token + "==").decode()
        except (ValueError, UnicodeDecodeError):
            return s3_error(
                "InvalidToken",
                "The continuation token provided is incorrect",
                400,
                request.url.path,
            )

    blobs = await crud_list_blobs_by_prefix(
        db,
        bucket_name,
        prefix=prefix,
        start_after=start_after,
        limit=1001,
    )
    results = []
    common_prefixes = set()

    for blob in blobs:
        if delimiter:
            remainder = blob.path[len(prefix) :]
            delimiter_index = remainder.find(delimiter)

            if delimiter_index >= 0:
                common_prefixes.add(
                    prefix + remainder[: delimiter_index + len(delimiter)]
                )
                continue

        results.append(blob)

    combined = [(blob.path, "object", blob) for blob in results]
    combined.extend((item, "prefix", None) for item in common_prefixes)
    combined.sort(key=lambda item: item[0])
    page = combined[:max_keys]
    truncated = len(combined) > max_keys or len(blobs) > 1000
    root = ET.Element("ListBucketResult", xmlns=S3_XMLNS)
    ET.SubElement(root, "Name").text = bucket_name
    ET.SubElement(root, "Prefix").text = prefix
    ET.SubElement(root, "KeyCount").text = str(len(page))
    ET.SubElement(root, "MaxKeys").text = str(max_keys)
    ET.SubElement(root, "IsTruncated").text = str(truncated).lower()

    if delimiter:
        ET.SubElement(root, "Delimiter").text = delimiter

    if continuation_token:
        ET.SubElement(root, "ContinuationToken").text = continuation_token
    elif start_after:
        ET.SubElement(root, "StartAfter").text = start_after

    for key, item_type, blob in page:
        if item_type == "prefix":
            common_prefix = ET.SubElement(root, "CommonPrefixes")
            ET.SubElement(common_prefix, "Prefix").text = key
            continue

        item = ET.SubElement(root, "Contents")
        ET.SubElement(item, "Key").text = blob.path
        ET.SubElement(item, "LastModified").text = format_timestamp(blob.updated_at)
        ET.SubElement(item, "ETag").text = f'"{blob.etag}"' if blob.etag else '""'
        ET.SubElement(item, "Size").text = str(blob.size)
        ET.SubElement(item, "StorageClass").text = "STANDARD"

    if truncated and page:
        next_key = page[-1][0]
        token = base64.urlsafe_b64encode(next_key.encode()).decode().rstrip("=")
        ET.SubElement(root, "NextContinuationToken").text = token

    return xml_response(root)


@router.put("/{bucket_name}/{path:path}")
async def upload_file(
    request: Request,
    bucket_name: str,
    path: str,
    db: AsyncIOMotorClient = Depends(get_database),
):
    bucket, error = await get_authorized_bucket(db, bucket_name, request)

    if error:
        return error

    if "tagging" in request.query_params:
        blob = await crud_get_blob_by_key(db, bucket_name, path)

        if not blob:
            return s3_error(
                "NoSuchKey", "The specified key does not exist", 404, request.url.path
            )

        tags, tagging_error = parse_object_tagging(await request.body(), request)

        if tagging_error:
            return tagging_error

        await crud_update_blob_properties(db, bucket_name, path, {"tags": tags})

        return Response(status_code=200)

    upload_id = request.query_params.get("uploadId")
    part_number = request.query_params.get("partNumber")

    if upload_id or part_number:
        if not upload_id or not part_number or not part_number.isdigit():
            return s3_error(
                "InvalidArgument",
                "A valid partNumber and uploadId are required",
                400,
                request.url.path,
            )

        number = int(part_number)

        if number < 1 or number > 10000:
            return s3_error(
                "InvalidArgument",
                "partNumber must be between 1 and 10000",
                400,
                request.url.path,
            )

        upload = await crud_get_multipart_upload(db, bucket_name, path, upload_id)

        if not upload:
            return s3_error(
                "NoSuchUpload",
                "The specified multipart upload does not exist",
                404,
                request.url.path,
            )

        body = await request.body()
        etag = hashlib.md5(body, usedforsecurity=False).hexdigest()
        file_id = await storage.put_file(body, f"{path}.part-{number}")
        await crud_save_multipart_part(db, upload, number, file_id, etag, len(body))

        return Response(status_code=200, headers={"ETag": f'"{etag}"'})

    copy_source = request.headers.get("x-amz-copy-source")

    if copy_source:
        source = unquote(copy_source).lstrip("/").split("/", 1)

        if len(source) != 2:
            return s3_error(
                "InvalidArgument", "The copy source is invalid", 400, request.url.path
            )

        source_bucket = await crud_get_bucket_by_name(db, source[0])

        if not source_bucket or source_bucket.owner.username != bucket.owner.username:
            return s3_error(
                "NoSuchKey", "The specified key does not exist", 404, copy_source
            )

        source_blob = await crud_get_blob_by_key(db, source[0], source[1])

        if not source_blob:
            return s3_error(
                "NoSuchKey", "The specified key does not exist", 404, copy_source
            )

        requested_encryption, encryption_error = get_requested_encryption(request)

        if encryption_error:
            return encryption_error

        source_file, file_reference = await storage.get_file_with_reference(
            source_blob.file
        )

        if file_reference != source_blob.file:
            await crud_update_blob_file_reference(
                db, source[0], source[1], file_reference
            )

        body = source_file.read()

        if source_blob.encrypted:
            try:
                body = decrypt_object(body, source[0], source[1])
            except EncryptionKeyError:
                return s3_error(
                    "InvalidRequest",
                    "The key for this encrypted object is unavailable",
                    500,
                    request.url.path,
                )
            except (InvalidTag, ValueError):
                return s3_error(
                    "InternalError",
                    "The encrypted object could not be authenticated",
                    500,
                    request.url.path,
                )

        content_type = source_blob.content_type
        encrypted = (
            requested_encryption
            if request.headers.get("x-amz-server-side-encryption")
            else source_blob.encrypted
        )
        metadata = source_blob.metadata
        tags = source_blob.tags
        public_read = source_blob.public_read

        if request.headers.get("x-amz-metadata-directive", "COPY") == "REPLACE":
            metadata = get_request_metadata(request)
            metadata_error = validate_object_metadata(metadata, request)

            if metadata_error:
                return metadata_error

        if request.headers.get("x-amz-tagging-directive", "COPY") == "REPLACE":
            tags, tagging_error = get_request_tags(request)

            if tagging_error:
                return tagging_error

        public_read, acl_error = get_requested_acl(request)

        if acl_error:
            return acl_error
    else:
        body = await request.body()
        content_type = request.headers.get("content-type", "application/octet-stream")
        encrypted, encryption_error = get_requested_encryption(request)

        if encryption_error:
            return encryption_error

        metadata = get_request_metadata(request)
        metadata_error = validate_object_metadata(metadata, request)

        if metadata_error:
            return metadata_error

        tags, tagging_error = get_request_tags(request)

        if tagging_error:
            return tagging_error

        public_read, acl_error = get_requested_acl(request)

        if acl_error:
            return acl_error

    stored_body = encrypt_object(body, bucket_name, path) if encrypted else body

    file_id = await storage.put_file(stored_body, path)
    etag = hashlib.md5(body, usedforsecurity=False).hexdigest()
    blob = BlobInDb(
        path=path,
        bucket_name=bucket_name,
        file=file_id,
        content_type=content_type,
        size=len(body),
        etag=etag,
        encrypted=encrypted,
        public_read=public_read,
        metadata=metadata,
        tags=tags,
    )
    await crud_upsert_s3_blob(db, blob)

    if copy_source:
        root = ET.Element("CopyObjectResult", xmlns=S3_XMLNS)
        ET.SubElement(root, "LastModified").text = format_timestamp(blob.updated_at)
        ET.SubElement(root, "ETag").text = f'"{etag}"'
        response = xml_response(root)

        if encrypted:
            response.headers["x-amz-server-side-encryption"] = "AES256"

        return response

    headers = {"ETag": f'"{etag}"'}

    if encrypted:
        headers["x-amz-server-side-encryption"] = "AES256"

    return Response(status_code=200, headers=headers)


@router.get("/{bucket_name}/{path:path}")
async def download_file(
    request: Request,
    bucket_name: str,
    path: str,
    db: AsyncIOMotorClient = Depends(get_database),
):
    upload_id = request.query_params.get("uploadId")

    if upload_id:
        _, error = await get_authorized_bucket(db, bucket_name, request)

        if error:
            return error

        upload = await crud_get_multipart_upload(db, bucket_name, path, upload_id)

        if not upload:
            return s3_error(
                "NoSuchUpload",
                "The specified multipart upload does not exist",
                404,
                request.url.path,
            )

        root = ET.Element("ListPartsResult", xmlns=S3_XMLNS)
        ET.SubElement(root, "Bucket").text = bucket_name
        ET.SubElement(root, "Key").text = path
        ET.SubElement(root, "UploadId").text = upload_id
        ET.SubElement(root, "PartNumberMarker").text = request.query_params.get(
            "part-number-marker", "0"
        )
        ET.SubElement(root, "MaxParts").text = "1000"
        ET.SubElement(root, "IsTruncated").text = "false"

        for part in sorted(
            upload.get("parts", []), key=lambda item: item["part_number"]
        ):
            item = ET.SubElement(root, "Part")
            ET.SubElement(item, "PartNumber").text = str(part["part_number"])
            ET.SubElement(item, "LastModified").text = format_timestamp(
                part["last_modified"]
            )
            ET.SubElement(item, "ETag").text = f'"{part["etag"]}"'
            ET.SubElement(item, "Size").text = str(part["size"])

        return xml_response(root)

    blob, error = await get_authorized_object(db, bucket_name, path, request)

    if error:
        return error

    if "tagging" in request.query_params:
        return object_tagging_response(blob.tags)

    result_file, file_reference = await storage.get_file_with_reference(blob.file)

    if file_reference != blob.file:
        await crud_update_blob_file_reference(db, bucket_name, path, file_reference)

    body = result_file.read()

    if blob.encrypted:
        try:
            body = decrypt_object(body, bucket_name, path)
        except EncryptionKeyError:
            return s3_error(
                "InvalidRequest",
                "The key for this encrypted object is unavailable",
                500,
                request.url.path,
            )
        except (InvalidTag, ValueError):
            return s3_error(
                "InternalError",
                "The encrypted object could not be authenticated",
                500,
                request.url.path,
            )

    headers = {
        "Content-Length": str(len(body)),
        "Last-Modified": blob.updated_at.strftime("%a, %d %b %Y %H:%M:%S GMT"),
        "Accept-Ranges": "bytes",
    }

    if blob.etag:
        headers["ETag"] = f'"{blob.etag}"'

    if blob.encrypted:
        headers["x-amz-server-side-encryption"] = "AES256"

    for name, value in blob.metadata.items():
        headers[f"x-amz-meta-{name}"] = value

    byte_range = request.headers.get("range")

    if byte_range:
        if "," in byte_range or not byte_range.startswith("bytes="):
            return s3_error(
                "InvalidRange",
                "The requested range is not satisfiable",
                416,
                request.url.path,
            )

        start_value, separator, end_value = byte_range[6:].partition("-")

        try:
            if not separator:
                raise ValueError

            if start_value:
                start = int(start_value)
                end = int(end_value) if end_value else len(body) - 1
            else:
                suffix_length = int(end_value)
                start = max(len(body) - suffix_length, 0)
                end = len(body) - 1

            if start < 0 or start >= len(body) or end < start:
                raise ValueError

            end = min(end, len(body) - 1)
        except ValueError:
            return s3_error(
                "InvalidRange",
                "The requested range is not satisfiable",
                416,
                request.url.path,
            )

        body = body[start : end + 1]
        headers["Content-Length"] = str(len(body))
        headers["Content-Range"] = f"bytes {start}-{end}/{blob.size}"

        return Response(
            body,
            status_code=206,
            media_type=blob.content_type,
            headers=headers,
        )

    return StreamingResponse(
        iter([body]), media_type=blob.content_type, headers=headers
    )


@router.head("/{bucket_name}/{path:path}")
async def check_file(
    request: Request,
    bucket_name: str,
    path: str,
    db: AsyncIOMotorClient = Depends(get_database),
):
    blob, error = await get_authorized_object(db, bucket_name, path, request)

    if error:
        return Response(status_code=error.status_code)

    headers = {
        "Content-Length": str(blob.size),
        "Last-Modified": blob.updated_at.strftime("%a, %d %b %Y %H:%M:%S GMT"),
        "Accept-Ranges": "bytes",
    }

    if blob.content_type:
        headers["Content-Type"] = blob.content_type

    if blob.etag:
        headers["ETag"] = f'"{blob.etag}"'

    if blob.encrypted:
        headers["x-amz-server-side-encryption"] = "AES256"

    for name, value in blob.metadata.items():
        headers[f"x-amz-meta-{name}"] = value

    return Response(status_code=200, headers=headers)


@router.delete("/{bucket_name}/{path:path}")
async def delete_object(
    request: Request,
    bucket_name: str,
    path: str,
    db: AsyncIOMotorClient = Depends(get_database),
):
    _, error = await get_authorized_bucket(db, bucket_name, request)

    if error:
        return error

    upload_id = request.query_params.get("uploadId")

    if upload_id:
        upload = await crud_get_multipart_upload(db, bucket_name, path, upload_id)

        if not upload:
            return s3_error(
                "NoSuchUpload",
                "The specified multipart upload does not exist",
                404,
                request.url.path,
            )

        await crud_delete_multipart_upload(db, upload_id, bucket_name)

        return Response(status_code=204)

    if "tagging" in request.query_params:
        blob = await crud_get_blob_by_key(db, bucket_name, path)

        if not blob:
            return s3_error(
                "NoSuchKey", "The specified key does not exist", 404, request.url.path
            )

        await crud_update_blob_properties(db, bucket_name, path, {"tags": {}})

        return Response(status_code=204)

    await crud_delete_blob_by_key(db, bucket_name, path)

    return Response(status_code=204)


@router.post("/{bucket_name}/{path:path}")
async def multipart_upload(
    request: Request,
    bucket_name: str,
    path: str,
    db: AsyncIOMotorClient = Depends(get_database),
):
    _, error = await get_authorized_bucket(db, bucket_name, request)

    if error:
        return error

    upload_id = request.query_params.get("uploadId")

    if not upload_id and "uploads" in request.query_params:
        encrypted, encryption_error = get_requested_encryption(request)

        if encryption_error:
            return encryption_error

        public_read, acl_error = get_requested_acl(request)

        if acl_error:
            return acl_error

        metadata = get_request_metadata(request)
        metadata_error = validate_object_metadata(metadata, request)

        if metadata_error:
            return metadata_error

        tags, tagging_error = get_request_tags(request)

        if tagging_error:
            return tagging_error

        upload_id = await crud_create_multipart_upload(
            db,
            bucket_name,
            path,
            request.headers.get("content-type", "application/octet-stream"),
            encrypted,
            public_read,
            metadata,
            tags,
        )
        root = ET.Element("InitiateMultipartUploadResult", xmlns=S3_XMLNS)
        ET.SubElement(root, "Bucket").text = bucket_name
        ET.SubElement(root, "Key").text = path
        ET.SubElement(root, "UploadId").text = upload_id
        response = xml_response(root)

        if encrypted:
            response.headers["x-amz-server-side-encryption"] = "AES256"

        return response

    if not upload_id:
        return s3_error(
            "NotImplemented", "Unsupported object POST operation", 501, request.url.path
        )

    upload = await crud_get_multipart_upload(db, bucket_name, path, upload_id)

    if not upload:
        return s3_error(
            "NoSuchUpload",
            "The specified multipart upload does not exist",
            404,
            request.url.path,
        )

    try:
        manifest = ET.fromstring(await request.body())
    except ET.ParseError:
        return s3_error(
            "MalformedXML",
            "The XML you provided was not well-formed",
            400,
            request.url.path,
        )

    parts_by_number = {part["part_number"]: part for part in upload.get("parts", [])}
    requested_parts = []

    for item in manifest.findall(".//{*}Part"):
        try:
            number = int(item.findtext("{*}PartNumber", ""))
        except ValueError:
            return s3_error(
                "InvalidPart",
                "The completion request contains an invalid part number",
                400,
                request.url.path,
            )

        part = parts_by_number.get(number)
        etag = item.findtext("{*}ETag", "").strip('"')

        if not part or part["etag"] != etag:
            return s3_error(
                "InvalidPart",
                "One or more of the specified parts could not be found",
                400,
                request.url.path,
            )

        requested_parts.append(part)

    if not requested_parts or requested_parts != sorted(
        requested_parts, key=lambda item: item["part_number"]
    ):
        return s3_error(
            "InvalidPartOrder",
            "The parts must be listed in ascending order",
            400,
            request.url.path,
        )

    body = bytearray()

    for part in requested_parts:
        part_file = await storage.get_file(part["file_id"])
        body.extend(part_file.read())

    content = bytes(body)
    encrypted = upload.get("encrypted", False)

    try:
        stored_content = (
            encrypt_object(content, bucket_name, path) if encrypted else content
        )
    except EncryptionKeyError:
        return s3_error(
            "InvalidRequest",
            "Server-side encryption is not configured",
            500,
            request.url.path,
        )

    file_id = await storage.put_file(stored_content, path)
    multipart_digest = b"".join(bytes.fromhex(part["etag"]) for part in requested_parts)
    etag = (
        hashlib.md5(multipart_digest, usedforsecurity=False).hexdigest()
        + f"-{len(requested_parts)}"
    )
    blob = BlobInDb(
        path=path,
        bucket_name=bucket_name,
        file=file_id,
        content_type=upload.get("content_type", "application/octet-stream"),
        size=len(content),
        etag=etag,
        encrypted=encrypted,
        public_read=upload.get("public_read", False),
        metadata=upload.get("metadata", {}),
        tags=upload.get("tags", {}),
    )
    await crud_upsert_s3_blob(db, blob)
    await crud_delete_multipart_upload(db, upload_id, bucket_name)
    root = ET.Element("CompleteMultipartUploadResult", xmlns=S3_XMLNS)
    ET.SubElement(root, "Location").text = f"/{bucket_name}/{path}"
    ET.SubElement(root, "Bucket").text = bucket_name
    ET.SubElement(root, "Key").text = path
    ET.SubElement(root, "ETag").text = f'"{etag}"'
    response = xml_response(root)

    if encrypted:
        response.headers["x-amz-server-side-encryption"] = "AES256"

    return response


@router.post("/{bucket_name}")
async def delete_objects(
    request: Request,
    bucket_name: str,
    db: AsyncIOMotorClient = Depends(get_database),
):
    _, error = await get_authorized_bucket(db, bucket_name, request)

    if error:
        return error

    if "delete" not in request.query_params:
        return s3_error(
            "NotImplemented", "Unsupported bucket POST operation", 501, request.url.path
        )

    try:
        request_xml = ET.fromstring(await request.body())
    except ET.ParseError:
        return s3_error(
            "MalformedXML",
            "The XML you provided was not well-formed",
            400,
            request.url.path,
        )

    root = ET.Element("DeleteResult", xmlns=S3_XMLNS)

    for item in request_xml.findall(".//{*}Object"):
        key = item.findtext("{*}Key", "")
        await crud_delete_blob_by_key(db, bucket_name, key)
        deleted = ET.SubElement(root, "Deleted")
        ET.SubElement(deleted, "Key").text = key

    return xml_response(root)
