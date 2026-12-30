"""
Support for storing custom Python types in the database, and getting them back.
"""
from collections.abc import Callable
from typing import Any

# to be combined in the detect_types argument of connect()
PARSE_DECLTYPES = 1
PARSE_COLNAMES = 2


class PrepareProtocol:
    """
    SQLite has a PrepareProtocol class that is passed to a values __conform__ method if it exists.

    This is not well documented, and the __conform__ method seems rejected in PEP 246. Still, the SQLite
    documentation mentions this
    """


converters: dict[str, Callable[[bytes], Any]] = {}
adapters: dict[tuple[type, type], Callable[[Any], Any]] = {}


def register_adapter(type_: type, adapter: Callable[[Any], Any]) -> None:
    """
    Register a function that converts a Python type into one of the types that are supported by MonetDBe.
    """
    adapters[(type_, PrepareProtocol)] = adapter


def register_converter(typename: str, converter: Callable[[bytes], Any]) -> None:
    """
    Register a function that converts a value from the database into a custom Python type.

    The function is called with a bytes object for all values of the given SQL type if PARSE_DECLTYPES is enabled in the
    detect_types argument of connect(), and for all columns with a name like `x [typename]` if PARSE_COLNAMES is.
    """
    converters[typename.upper()] = converter
