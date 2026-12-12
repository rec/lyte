"""Bounded undo history for working score documents."""

from collections.abc import Callable
from functools import cached_property

from pydantic import BaseModel

MAX_HISTORY_BYTES = 32 * 1024 * 1024


class DocumentEdit(BaseModel, frozen=True):
    entry: str
    output: str
    before: str
    after: str

    @cached_property
    def size(self) -> int:
        return len(self.before.encode()) + len(self.after.encode())


class DocumentHistory:
    def __init__(self, restore: Callable[[str, str, str], None]) -> None:
        self.restore = restore
        self.applied: list[DocumentEdit] = []
        self.undone: list[DocumentEdit] = []

    def apply(self, edit: DocumentEdit) -> None:
        if edit.size > MAX_HISTORY_BYTES:
            raise ValueError(
                'Edit exceeds the 32 MiB undo limit. Reduce the score size.'
            )
        self.restore(edit.entry, edit.output, edit.after)
        self.applied.append(edit)
        self.undone.clear()
        size = sum(e.size for e in self.applied)
        while len(self.applied) > 100 or size > MAX_HISTORY_BYTES:
            size -= self.applied.pop(0).size

    def undo(self) -> None:
        if not self.applied:
            raise ValueError('There is no edit to undo')
        edit = self.applied[-1]
        self.restore(edit.entry, edit.output, edit.before)
        self.undone.append(self.applied.pop())

    def redo(self) -> None:
        if not self.undone:
            raise ValueError('There is no edit to redo')
        edit = self.undone[-1]
        self.restore(edit.entry, edit.output, edit.after)
        self.applied.append(self.undone.pop())
