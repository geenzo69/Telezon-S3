from typing import Optional

from app.crud.user import crud_get_user_by_access_key_id
from starlette.requests import Request

from app.models.user import UserInDb
from app.s3.awssig import AWSSigV4Verifier


async def get_request_user(db, request: Request) -> Optional[UserInDb]:
    credential = request.query_params.get("X-Amz-Credential", "")

    if not credential:
        authorization = request.headers.get("authorization", "")

        for parameter in authorization.removeprefix("AWS4-HMAC-SHA256 ").split(","):
            key, separator, value = parameter.strip().partition("=")

            if separator and key == "Credential":
                credential = value
                break

    access_key_id = credential.split("/", 1)[0]

    if not access_key_id:
        return None

    return await crud_get_user_by_access_key_id(db, access_key_id)


async def aws_sig_verify(user: UserInDb, request: Request):
    body = await request.body()
    headers = dict(**request.headers)
    headers["X-Amz-Date"] = headers.get("x-amz-date", "")
    path = request.scope.get("raw_path", request.url.path.encode("ascii")).decode(
        "ascii"
    )
    credential = request.query_params.get("X-Amz-Credential", "")

    if not credential:
        authorization = headers.get("authorization", "")

        for parameter in authorization.removeprefix("AWS4-HMAC-SHA256 ").split(","):
            key, separator, value = parameter.strip().partition("=")

            if separator and key == "Credential":
                credential = value
                break

    credential_parts = credential.split("/")
    region = credential_parts[2] if len(credential_parts) > 2 else "us-east-1"

    v = AWSSigV4Verifier(
        request_method=request.method,
        uri_path=path,
        query_string=str(request.query_params),
        headers=headers,
        body=body,
        region=region,
        service="s3",
        key_mapping={user.access_key_id: user.secret_key},
        timestamp_mismatch=None,
    )
    try:
        v.verify()
        return True
    except Exception:
        return False
