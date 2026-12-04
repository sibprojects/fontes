import builtins
from datetime import datetime
from typing import Protocol
from uuid import UUID

from fontes.domain.answers import Answer


class QuestionRepository(Protocol):
    """History of asked questions and their verified answers."""

    async def add(self, answer: Answer) -> None: ...

    async def get(self, id: UUID) -> Answer | None: ...

    async def list(self, limit: int) -> builtins.list[Answer]:
        """The newest `limit` answers, newest first."""
        ...

    async def delete_before(self, cutoff: datetime) -> int:
        """Delete answers created before `cutoff`; returns how many.

        Follow-ups of a deleted answer stay, unlinked.
        """
        ...
