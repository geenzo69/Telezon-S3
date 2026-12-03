from pydantic import BaseModel, Field

from app.models.bucket import BucketBase
from app.models.db_model import DateTimeModelMixin
from app.models.user import User


class BlobFilterParams(BaseModel):
    path: str = ""
    bucket_name: str = ""
    limit: int = 20
    offset: int = 0


class BlobBase(BaseModel):
    path: str
    file: str = ""
    content_type: str = ""
    size: int = 0
    encrypted: bool = False
    public_read: bool = False
    metadata: dict[str, str] = Field(default_factory=dict)
    tags: dict[str, str] = Field(default_factory=dict)


class BlobInDb(BlobBase, DateTimeModelMixin):
    bucket_name: str = ""
    etag: str = ""


class Blob(BlobBase, DateTimeModelMixin):
    bucket: BucketBase
    owner: User


class BlobInCreate(BlobBase):
    pass
