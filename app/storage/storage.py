from abc import ABC


class Storage(ABC):
    async def put_file(self, file: bytes, filename: str) -> str:
        pass

    async def get_file(self, file_id: str):
        pass

    async def get_file_with_reference(self, file_id: str):
        return await self.get_file(file_id), file_id
