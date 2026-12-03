import base64
import binascii
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import FILE_ENCRYPTION_KEY

ENVELOPE_PREFIX = b"TZS1"
NONCE_SIZE = 12


class EncryptionKeyError(Exception):
    pass


def get_encryption_key() -> bytes:
    if not FILE_ENCRYPTION_KEY:
        raise EncryptionKeyError("File encryption is not configured")

    try:
        key = base64.b64decode(
            FILE_ENCRYPTION_KEY.encode("ascii"), altchars=b"-_", validate=True
        )
    except (binascii.Error, ValueError, UnicodeEncodeError) as error:
        raise EncryptionKeyError(
            "FILE_ENCRYPTION_KEY must be URL-safe base64"
        ) from error

    if len(key) != 32:
        raise EncryptionKeyError("FILE_ENCRYPTION_KEY must decode to exactly 32 bytes")

    return key


def is_encryption_configured() -> bool:
    try:
        get_encryption_key()
    except EncryptionKeyError:
        return False

    return True


def encrypt_object(data: bytes, bucket_name: str, path: str) -> bytes:
    nonce = os.urandom(NONCE_SIZE)
    ciphertext = AESGCM(get_encryption_key()).encrypt(
        nonce, data, _associated_data(bucket_name, path)
    )

    return ENVELOPE_PREFIX + nonce + ciphertext


def decrypt_object(data: bytes, bucket_name: str, path: str) -> bytes:
    envelope_size = len(ENVELOPE_PREFIX) + NONCE_SIZE + 16

    if len(data) < envelope_size or not data.startswith(ENVELOPE_PREFIX):
        raise ValueError("Encrypted object has an invalid envelope")

    nonce_start = len(ENVELOPE_PREFIX)
    nonce_end = nonce_start + NONCE_SIZE

    return AESGCM(get_encryption_key()).decrypt(
        data[nonce_start:nonce_end],
        data[nonce_end:],
        _associated_data(bucket_name, path),
    )


def _associated_data(bucket_name: str, path: str) -> bytes:
    return f"Telezon-S3\0{bucket_name}\0{path}".encode("utf-8")
