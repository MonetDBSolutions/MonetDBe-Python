# monetdbe/dbapi2.py: the DB-API 2.0 interface
#
# Copyright (C) 2004-2005 Gerhard Häring <gh@ghaering.de>
#
# This file is part of pymonetdbe.
#
# This software is provided 'as-is', without any express or implied
# warranty.  In no event will the authors be held liable for any damages
# arising from the use of this software.
#
# Permission is granted to anyone to use this software for any purpose,
# including commercial applications, and to alter it and redistribute it
# freely, subject to the following restrictions:
#
# 1. The origin of this software must not be misrepresented; you must not
#    claim that you wrote the original software. If you use this software
#    in a product, an acknowledgment in the product documentation would be
#    appreciated but is not required.
# 2. Altered source versions must be plainly marked as such, and must not be
#    misrepresented as being the original software.
# 3. This notice may not be removed or altered from any source distribution.
from datetime import date, datetime, time
from time import localtime
from typing import Any

from monetdbe.connection import Connection

paramstyle = "qmark"
threadsafety = 1
apilevel = "2.0"
Date = date
Time = time
Timestamp = datetime
Binary = memoryview


class DBAPITypeObject(frozenset):
    """
    To be compared with the type_code in the description of a cursor.
    """

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            return other in self
        return super().__eq__(other)

    def __ne__(self, other: object) -> bool:
        return not self == other

    __hash__ = frozenset.__hash__


STRING = DBAPITypeObject(('char', 'varchar', 'clob', 'url', 'inet', 'json', 'uuid', 'xml'))
BINARY = DBAPITypeObject(('blob',))
NUMBER = DBAPITypeObject(('tinyint', 'smallint', 'int', 'bigint', 'hugeint', 'decimal', 'real', 'double'))
DATETIME = DBAPITypeObject(('date', 'time', 'timetz', 'timestamp', 'timestamptz'))
ROWID = DBAPITypeObject(('oid',))


def connect(*args: Any, **kwargs: Any) -> Connection:
    factory = kwargs.pop('factory', None) or Connection
    database = args[0] if args else kwargs.get('database')
    if isinstance(database, str) and database.startswith(('monetdb://', 'monetdbs://', 'mapi:monetdb://')):
        return _connect_to_server(*args, **kwargs)
    return factory(*args, **kwargs)  # type: ignore[no-any-return]


connect.__doc__ = f"""{Connection.__init__.__doc__}
        If the database is a URL that starts with `monetdb://` a connection to a MonetDB server is returned. This
        requires pymonetdb, and the other arguments are passed to pymonetdb.connect().
    """


def _connect_to_server(*args: Any, **kwargs: Any) -> Any:
    try:
        import pymonetdb  # type: ignore[import-untyped, import-not-found, unused-ignore]
    except ImportError as e:
        raise ImportError("pymonetdb is required to connect to a MonetDB server, install it with: "
                          "pip install monetdbe[server]") from e
    return pymonetdb.connect(*args, **kwargs)


def DateFromTicks(ticks: float) -> date:
    return Date(*localtime(ticks)[:3])


def TimeFromTicks(ticks: float) -> time:
    return Time(*localtime(ticks)[3:6])


def TimestampFromTicks(ticks: float) -> datetime:
    return Timestamp(*localtime(ticks)[:6])


__all__ = ['BINARY', 'Binary', 'Connection', 'DATETIME', 'Date', 'DateFromTicks', 'NUMBER', 'ROWID', 'STRING', 'Time',
           'TimeFromTicks', 'Timestamp', 'TimestampFromTicks', 'apilevel', 'connect', 'paramstyle',
           'threadsafety']
