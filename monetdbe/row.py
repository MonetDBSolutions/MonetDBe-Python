"""
This module contains the monetdbe row class.
"""
from collections.abc import Iterable, Iterator, Sequence
from typing import Any

from monetdbe.cursors import Cursor


class Row:
    """
    A Row is a non-standard SQLite compatible data container. It tries to mimic a tuple in most of its features.

    It supports mapping access by column name and index, iteration, representation, equality testing and len().

    If two Row objects have exactly the same columns and their members are equal, they compare equal.
    """

    def __init__(self, cur: Cursor, row: Iterable[Any]):
        if not issubclass(type(cur), Cursor):  # an object can lie about its class
            raise TypeError(f"cur should be a Cursor, not {type(cur)}")
        self._row = tuple(row)
        self._keys: tuple[str, ...] = tuple(column.name for column in cur.description or ())

    def __hash__(self) -> int:
        return hash(self._keys) ^ hash(self._row)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Row):
            return self._keys == other._keys and self._row == other._row
        return NotImplemented

    def __iter__(self) -> Iterator[Any]:
        return iter(self._row)

    def __len__(self) -> int:
        return len(self._row)

    def __getitem__(self, item: Any) -> Any:
        if isinstance(item, (int, slice)):
            return self._row[item]
        if isinstance(item, str):
            try:
                return self._row[self._keys.index(item)]
            except ValueError:
                raise IndexError(f"No column with name '{item}'") from None
        raise TypeError(f"type {type(item)} not supported")

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {dict(zip(self._keys, self._row))}>"

    def keys(self) -> tuple[str, ...]:
        return self._keys


Sequence.register(Row)
