"""
A thin object oriented layer on top of the MonetDBe C API.
"""
import ctypes
import os
from collections.abc import Mapping, Sequence
from datetime import timedelta, timezone, tzinfo
from pathlib import Path
from sys import is_finalizing
from time import monotonic
from typing import Any

import numpy as np

from monetdbe import exceptions
from monetdbe._cffi.append import ColumnBuffer, TableColumn, fill_column
from monetdbe._cffi.bind import ParameterInfo, bind
from monetdbe._cffi.convert import Column
from monetdbe._cffi.engine import close_database, engine, open_database, thread_state
from monetdbe._cffi.errors import check_error
from monetdbe._lowlevel import ffi, lib


def version() -> str:
    return ffi.string(lib.monetdbe_version()).decode()


def encode(text: str) -> bytes:
    if '\0' in text:
        raise ValueError("MonetDB doesn't support null characters in a string")
    return text.encode()


class Result:
    """
    The result of a single query. Independent of the other results of a connection.
    """

    _key: int | None = None

    def __init__(self, internal: 'Internal', raw: Any):
        self._internal = internal
        self._key = internal.register_result(raw)
        self.count: int = raw.nrows
        self.last_id: int = raw.last_id
        self.columns: list[Column] = []
        p_column = ffi.new("monetdbe_column **")
        for index in range(raw.ncols):
            check_error(lib.monetdbe_result_fetch(raw, p_column, index))
            self.columns.append(Column(internal.database, p_column[0], self.count, internal.timezone))

    def close(self) -> None:
        self.columns = []
        key, self._key = self._key, None
        if key is not None:
            self._internal.cleanup_result(key)

    def __del__(self) -> None:
        self.close()


class Statement:
    """
    A prepared statement.
    """

    def __init__(self, internal: 'Internal', query: str):
        self._internal = internal
        p_statement = ffi.new("monetdbe_statement **")
        p_result = ffi.new("monetdbe_result **")
        check_error(lib.monetdbe_prepare(internal.database, encode(query), p_statement, p_result))
        self._raw = p_statement[0]
        self.parameters: list[ParameterInfo] = []
        if p_result[0]:
            description = Result(internal, p_result[0])
            values = {column.info.name: column.to_list() for column in description.columns}
            description.close()
            # the output columns are also listed, and these do have a name
            rows = zip(values['type'], values['digits'], values['scale'], values['column'])
            types = [(type_, digits, scale) for type_, digits, scale, column in rows if column is None]
            count = self._raw.nparam
            if count:
                self.parameters = [ParameterInfo(self._raw.type[i], *types[len(types) - count + i])
                                   for i in range(count)]

    def bind(self, parameters: Sequence[Any]) -> None:
        for index, (value, info) in enumerate(zip(parameters, self.parameters)):
            bind(self._raw, value, index, info)

    def execute(self) -> int:
        """
        Returns: the number of affected rows
        """
        affected_rows = ffi.new("monetdbe_cnt *", -1)
        check_error(lib.monetdbe_execute(self._raw, ffi.NULL, affected_rows))
        return affected_rows[0]

    def close(self) -> None:
        raw, self._raw = self._raw, None
        if raw and self._internal.is_open:
            check_error(lib.monetdbe_cleanup_statement(self._internal.database, raw))


class Internal:
    """
    A connection to the database.
    """

    def __init__(
            self,
            dbdir: Path | None = None,
            memorylimit: int = 0,
            querytimeout: int = 0,
            sessiontimeout: int = 0,
            nr_threads: int = 0,
            mapi_server_host: str | None = None,
            mapi_server_port: int | None = None,
            mapi_server_usock: Path | None = None,
            trace_file: Path | None = None,
    ):
        self._database: Any = None
        self._deadline: float | None = None
        self._results: dict[int, Any] = {}
        self._pid = os.getpid()
        self._guard_token = thread_state.guard.token
        self._orphans = thread_state.guard.orphans
        self._has_port = mapi_server_host != "none" and bool(
            mapi_server_host or mapi_server_usock or mapi_server_port is not None)
        self.timezone: tzinfo = timezone.utc

        keep_alive: list[Any] = []

        def string(value: Any) -> Any:
            if value is None:
                return ffi.NULL
            keep_alive.append(ffi.new("char[]", encode(str(value))))
            return keep_alive[-1]

        options = ffi.new("monetdbe_options *")
        options.memorylimit = memorylimit
        options.nr_threads = nr_threads
        options.trace_file = string(trace_file)
        if mapi_server_host or mapi_server_usock or mapi_server_port is not None:
            server = ffi.new("monetdbe_mapi_server *")
            keep_alive.append(server)
            server.host = string(mapi_server_host)
            server.port = string(mapi_server_port)
            server.usock = string(mapi_server_usock)
            options.mapi_server = server

        thread_state.guard.reap()
        url = None if dbdir is None else str(dbdir)
        engine.acquire(url, options)
        try:
            self._database = open_database(url, options)
        except BaseException:
            engine.release()
            raise
        thread_state.guard.connections.add(self)
        # MonetDBe has options for this, but these use microseconds. And closing an expired session doesn't work.
        self._deadline = monotonic() + sessiontimeout if sessiontimeout else None
        if querytimeout:
            try:
                self.query(f"CALL sys.setquerytimeout({int(querytimeout)})")
            except BaseException:
                self.shutdown()
                raise

    def __del__(self) -> None:
        if not getattr(self, '_database', None) or self._pid != os.getpid():
            return
        if self._owned_by_current_thread():
            self.shutdown()
        else:
            # only the thread that opened the database can close it
            database, results = self._database, self._results
            self._orphans.append(lambda: _shutdown(database, results))

    def _owned_by_current_thread(self) -> bool:
        return thread_state.guard.token is self._guard_token

    @property
    def is_open(self) -> bool:
        return self._database is not None

    @property
    def database(self) -> Any:
        """
        The low level handle. Verifies that we are allowed to use it.
        """
        if self._database is None:
            raise exceptions.ProgrammingError("The connection has been closed")
        if not self._owned_by_current_thread():
            raise exceptions.ProgrammingError(
                "MonetDBe objects created in a thread can only be used in that same thread. "
                "Open a new connection to the same database in every thread.")
        if self._pid != os.getpid():
            raise exceptions.ProgrammingError("A connection can't be used in a forked process")
        if self._deadline and monotonic() > self._deadline:
            raise exceptions.OperationalError("The session timeout is expired")
        if self._orphans:
            thread_state.guard.reap()
        return self._database

    def close(self) -> None:
        if self._database is not None:
            self._deadline = None
            _ = self.database  # check if we are allowed to do this
            self.shutdown()

    def shutdown(self) -> None:
        """
        Close the connection. Should be called from the thread that opened it.
        """
        database, self._database = self._database, None
        results, self._results = self._results, {}
        if database is not None:
            _shutdown(database, results)

    def register_result(self, raw: Any) -> int:
        key = int(ffi.cast("uintptr_t", raw))
        self._results[key] = raw
        return key

    def cleanup_result(self, key: int) -> None:
        if self._database is None or self._pid != os.getpid():
            return  # already done when the connection was closed
        if not self._owned_by_current_thread():
            self._orphans.append(lambda: self.cleanup_result(key))
            return
        raw = self._results.pop(key, None)
        if raw is not None:
            lib.monetdbe_cleanup_result(self._database, raw)

    def query(self, query: str) -> tuple[Result | None, int]:
        """
        Execute a query.

        Returns:
            The result, if there is any, and the number of affected rows. The latter is -1 if this is not known.
        """
        p_result = ffi.new("monetdbe_result **")
        affected_rows = ffi.new("monetdbe_cnt *", -1)
        check_error(lib.monetdbe_query(self.database, encode(query), p_result, affected_rows))
        result = Result(self, p_result[0]) if p_result[0] else None
        return result, affected_rows[0]

    def fetch(self, query: str) -> list[tuple[Any, ...]]:
        """
        Execute a query and return all rows.
        """
        result, _ = self.query(query)
        if not result:
            return []
        rows = list(zip(*[column.to_list() for column in result.columns]))
        result.close()
        return rows

    def prepare(self, query: str) -> Statement:
        return Statement(self, query)

    def set_autocommit(self, value: bool) -> None:
        check_error(lib.monetdbe_set_autocommit(self.database, int(value)))

    def get_autocommit(self) -> bool:
        value = ffi.new("int *")
        check_error(lib.monetdbe_get_autocommit(self.database, value))
        return bool(value[0])

    def in_transaction(self) -> bool:
        return bool(lib.monetdbe_in_transaction(self.database))

    def set_timezone(self, offset: timedelta) -> None:
        """
        Set the time zone of the session. All time stamps with a time zone we return will be in this time zone.
        """
        minutes = round(offset.total_seconds() / 60)
        sign = '-' if minutes < 0 else '+'
        hours, minutes_ = divmod(abs(minutes), 60)
        self.query(f"SET TIME ZONE INTERVAL '{sign}{hours:02d}:{minutes_:02d}' HOUR TO MINUTE")
        self.timezone = timezone(timedelta(minutes=minutes))

    def get_columns(self, table: str, schema: str = 'sys') -> list[tuple[str, int]]:
        """
        Returns: the name and the low level type of every column in a table
        """
        p_count = ffi.new('size_t *')
        p_columns = ffi.new('monetdbe_column **')
        check_error(lib.monetdbe_get_columns(self.database, encode(schema), encode(table), p_count, p_columns))
        return [(ffi.string(p_columns[0][i].name).decode(), p_columns[0][i].type) for i in range(p_count[0])]

    def append(self, table: str, data: Mapping[str, Any], schema: str = 'sys') -> int:
        """
        Append columns to a table. This is a lot faster than using INSERT statements.

        Returns: the number of appended rows
        """
        from monetdbe.monetize import monet_identifier_escape

        # the API doesn't give us the digits and scale of the columns in a table, but a result does
        result, _ = self.query(f"SELECT * FROM {monet_identifier_escape(schema)}.{monet_identifier_escape(table)} "
                               "WHERE false")
        assert result
        table_columns = [TableColumn(column.info, column.null) for column in result.columns]
        result.close()

        names = [column.info.name for column in table_columns]
        if set(names) != set(data):
            raise exceptions.ProgrammingError(
                f"Appended column names ({', '.join(str(i) for i in data)}) "
                f"don't match existing column names ({', '.join(names)})")

        arrays = [data[name] if isinstance(data[name], np.ndarray) else np.asarray(data[name]) for name in names]
        counts = {len(array) if array.ndim == 1 else -1 for array in arrays}
        if len(counts) != 1 or -1 in counts:
            raise exceptions.ProgrammingError("The columns should be one dimensional and have the same length")
        count = counts.pop()

        buffers: list[ColumnBuffer] = [fill_column(column, array) for column, array in zip(table_columns, arrays)]
        if not count:
            return 0

        columns = ffi.new("monetdbe_column[]", len(names))
        pointers = ffi.new("monetdbe_column *[]", len(names))
        encoded = [ffi.new("char[]", name.encode()) for name in names]
        for i, (column, buffer) in enumerate(zip(table_columns, buffers)):
            columns[i].type = column.info.c_type
            columns[i].count = count
            columns[i].name = encoded[i]
            columns[i].data = ffi.cast("void *", buffer.pointer)
            pointers[i] = ffi.addressof(columns, i)
        check_error(lib.monetdbe_append(self.database, encode(schema), encode(table), pointers, len(names)))
        return count

    def load_extension(self, path: Path) -> None:
        # MonetDB only looks for modules in its own directories and doesn't complain if there is nothing there. Once the
        # library is part of the process it finds the module by its name: lib_example.so contains the module example.
        database = self.database
        try:
            ctypes.CDLL(str(path.resolve(strict=True)), mode=ctypes.RTLD_GLOBAL)
        except OSError as e:
            raise exceptions.OperationalError(f"Failed to load the extension: {e}") from e
        name = path.name.split(".")[0].removeprefix("lib").removeprefix("_")
        check_error(lib.monetdbe_load_extension(database, encode(name)))

    def get_port(self) -> int | None:
        """
        The port other MonetDB clients can use to connect to this database.
        """
        _ = self.database  # raises an exception if closed
        if not self._has_port:
            return None
        port = lib.monetdbe_get_mapi_port()
        return int(ffi.string(port)) if port else None


def _shutdown(database: Any, results: dict[int, Any]) -> None:
    if is_finalizing():
        return  # the background thread is already gone, and so are we
    try:
        for raw in results.values():
            lib.monetdbe_cleanup_result(database, raw)
        close_database(database)
    finally:
        engine.release()
