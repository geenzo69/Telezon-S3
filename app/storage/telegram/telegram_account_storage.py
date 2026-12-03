import io
import json

from pyrogram import Client
from pyrogram.errors import FileReferenceExpired
from pyrogram.file_id import FileId, FileType, FileUniqueId, FileUniqueType

from app.core.config import CID, SESSION_STRING, TELEGRAM_API_HASH, TELEGRAM_API_ID
from app.storage import Storage


class TelegramAccountStorage(Storage):
    def client(self):
        return Client(
            "telegram",
            api_id=TELEGRAM_API_ID,
            api_hash=TELEGRAM_API_HASH,
            session_string=SESSION_STRING,
            in_memory=True,
        )

    async def put_file(self, file: bytes, filename: str) -> str:
        document = io.BytesIO(file)

        async with self.client() as app:
            async for _ in app.get_dialogs():
                pass
            response = await app.send_document(int(CID), document, file_name=filename)
            return json.dumps(
                {
                    "message_id": response.id,
                    "file_id": response.document.file_id,
                },
                separators=(",", ":"),
            )

    async def get_file(self, file_id: str) -> io.BufferedReader:
        file, _ = await self.get_file_with_reference(file_id)

        return file

    async def get_file_with_reference(self, file_id: str):
        async with self.client() as app:
            async for _ in app.get_dialogs():
                pass

            reference = self._decode_reference(file_id)

            if reference:
                message = await app.get_messages(
                    int(CID), reference["message_id"], replies=0
                )

                if not message or not message.document:
                    raise FileNotFoundError("The Telegram source message was not found")

                current_reference = self._encode_reference(
                    message.id, message.document.file_id
                )
                file = await app.download_media(message, in_memory=True)
            else:
                try:
                    file = await app.download_media(file_id, in_memory=True)
                    current_reference = file_id
                except FileReferenceExpired:
                    message = await self._find_source_message(app, file_id)
                    current_reference = self._encode_reference(
                        message.id, message.document.file_id
                    )
                    file = await app.download_media(message, in_memory=True)

            file.seek(0)

            return file, current_reference

    @staticmethod
    def _decode_reference(file_id: str):
        try:
            reference = json.loads(file_id)
        except (TypeError, json.JSONDecodeError):
            return None

        if isinstance(reference, dict) and isinstance(reference.get("message_id"), int):
            return reference

        return None

    @staticmethod
    def _encode_reference(message_id: int, file_id: str) -> str:
        return json.dumps(
            {"message_id": message_id, "file_id": file_id}, separators=(",", ":")
        )

    async def _find_source_message(self, app: Client, file_id: str):
        decoded_file_id = FileId.decode(file_id)

        if decoded_file_id.file_type != FileType.DOCUMENT:
            raise FileNotFoundError("Only document file references can be recovered")

        unique_id = FileUniqueId(
            file_unique_type=FileUniqueType.DOCUMENT,
            media_id=decoded_file_id.media_id,
        ).encode()

        async for message in app.get_chat_history(int(CID)):
            if message.document and message.document.file_unique_id == unique_id:
                return message

        raise FileNotFoundError(
            "The Telegram source document was not found in the channel"
        )
