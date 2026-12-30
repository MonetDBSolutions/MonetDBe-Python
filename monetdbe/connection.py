"""
This module contains the monetdbe connection class.
"""
from collections.abc import Callable, Iterable, Iterator, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    NoReturn,
)
from urllib.parse import parse_qsl, unquote, urlsplit
from urllib.request import url2pathname
from warnings import warn
from weakref import WeakSet

from monetdbe import exceptions
from monetdbe.cursors import Cursor, Description  # noqa: F401
from monetdbe.formatting import parameters_type

if TYPE_CHECKING:
    from monetdbe._cffi.internal import Internal

hot_snapshot_suffixes = ('.tar', '.tar.gz', '.tar.lz4', '.tar.bz2', '.tar.xz')

# the options that can be used in a URI
uri_options: dict[str, Callable[[str], Any]] = {
    'timeout': int,
    'nr_threads': int,
    'memorylimit': int,
    'querytimeout': int,
    'autocommit': lambda value: value.lower() in ('1', 'true', 'yes', 'on'),
    'host': str,
    'port': int,
    'usock': str,
    'logging': str,
}


def _parse_uri(uri: str) -> dict[str, Any]:
    """
    Convert a URI like `file:path?mode=memory&nr_threads=4` to connection options.
    """
    parts = urlsplit(uri)
    if parts.scheme != 'file':
        raise exceptions.OperationalError(f"Can't open '{uri}', only URI's that start with file: are supported")
    if parts.netloc not in ('', 'localhost'):
        raise exceptions.OperationalError(f"Invalid host in URI: {parts.netloc}")
    path = url2pathname(parts.path) if parts.path.startswith('/') else unquote(parts.path)
    result: dict[str, Any] = {'database': path or None}
    for name, value in parse_qsl(parts.query, keep_blank_values=True):
        if name == 'mode':
            if value == 'memory':
                result['database'] = None
            elif value == 'ro':
                raise exceptions.NotSupportedError("MonetDBe can't open a database in read-only mode")
            elif value == 'rw':
                if path and path != ':memory:' and not Path(path).exists():
                    raise exceptions.OperationalError(f"Database '{path}' doesn't exist")
            elif value != 'rwc':
                raise exceptions.OperationalError(f"Unknown mode '{value}' in URI")
        elif name in uri_options:
            try:
                result[name] = uri_options[name](value)
            except ValueError:
                raise exceptions.OperationalError(f"Invalid value for {name} in URI: '{value}'") from None
        else:
            raise exceptions.OperationalError(f"Unknown option '{name}' in URI")
    return result


class Connection:
    def __init__(self,
                 database: str | Path | None = None,
                 uri: bool = False,
                 timeout: int = 0,
                 detect_types: int = 0,
                 check_same_thread: bool = True,
                 autocommit: bool = False,
                 nr_threads: int = 0,
                 memorylimit: int = 0,
                 querytimeout: int = 0,
                 logging: str | Path | None = None,
                 username: str | None = None,
                 password: str | None = None,
                 host: str | None = None,
                 port: int | None = None,
                 usock: str | Path | None = None
                 ):
        """
        Open a database. All connections in a process should use the same database, and a connection can only be used by
        the thread that created it.

        Args:
            database: The path to you database. Leave empty or use the `:memory:` string to start an in-memory database.
                      All open connections to an in-memory database share the same data.
            uri: if true, database is interpreted as a URI. This allows you to specify options, for example
                 `file:path/to/database?nr_threads=2`.
            timeout: The session / connection timeout in seconds, 0 = no limit (default)
            detect_types:  defaults to 0 (i. e. off, no type detection), you can set it to any combination of
                           PARSE_DECLTYPES and PARSE_COLNAMES to turn type detection on.
            check_same_thread: Only True is supported. Open a connection in every thread instead.
            autocommit: Enable autocommit mode
            nr_threads: to control the level of parallelism, 0 = all cores (default)
            memorylimit: to control the memory footprint allowed in :memory: mode in MB, 0 = no limit (default)
            querytimeout: The query timeout in seconds, 0 = no limit (default)
            logging: the file location for the tracer files
            username: not supported, use a `monetdb://` URL or pymonetdb to connect to a remote server
            password: not supported, use a `monetdb://` URL or pymonetdb to connect to a remote server
            host: listen on this address for connections of other MonetDB clients. Use `none` to disable TCP/IP.
            port: TCP/IP port to listen on for connections of other MonetDB clients, 0 = pick a free port
            usock: Unix domain socket to listen on for connections of other MonetDB clients
        """
        # import these here so we can import this file without having access to _cffi (yet)
        from monetdbe._cffi import check_if_we_can_import_lowlevel
        check_if_we_can_import_lowlevel()
        from monetdbe._cffi.internal import Internal

        self._internal: Internal | None = None

        if uri and isinstance(database, str):
            options = _parse_uri(database)
            database = options.get('database')
            timeout = options.get('timeout', timeout)
            nr_threads = options.get('nr_threads', nr_threads)
            memorylimit = options.get('memorylimit', memorylimit)
            querytimeout = options.get('querytimeout', querytimeout)
            autocommit = options.get('autocommit', autocommit)
            host = options.get('host', host)
            port = options.get('port', port)
            usock = options.get('usock', usock)
            logging = options.get('logging', logging)

        if username or password:
            raise exceptions.NotSupportedError("An embedded database has no users. Use a monetdb:// URL or pymonetdb "
                                               "to connect to a MonetDB server.")
        if not check_same_thread:
            raise exceptions.NotSupportedError("A MonetDBe connection can't be shared between threads. Open a new "
                                               "connection to the same database in every thread.")

        if not database or database == ':memory:':  # the latter is for sqlite compatibility
            path = None
        elif isinstance(database, str):
            path = Path(database).resolve()
        elif hasattr(database, '__fspath__'):  # Deal with Path like objects
            path = Path(database.__fspath__()).resolve()
        else:
            raise TypeError(f"database should be a string or a path, not {type(database)}")

        self.row_factory: Callable[[Cursor, tuple], Any] | None = None
        self.text_factory: Callable[[str], Any] | None = None
        self.total_changes = 0
        self.isolation_level = None
        self._detect_types = detect_types
        self._load_extension = False
        self._in_memory = path is None
        self._trace_callback: Callable[[str], Any] | None = None
        self._cursors: WeakSet[Cursor] = WeakSet()

        internal = Internal(
            dbdir=path,
            memorylimit=memorylimit,
            nr_threads=nr_threads,
            querytimeout=querytimeout,
            sessiontimeout=int(timeout),
            mapi_server_host=host,
            mapi_server_port=port,
            mapi_server_usock=Path(usock).resolve() if usock else None,
            trace_file=Path(logging).resolve() if logging else None,
        )
        try:
            internal.set_timezone(datetime.now().astimezone().utcoffset() or timedelta())
            internal.set_autocommit(autocommit)
        except BaseException:
            internal.close()
            raise
        self._internal = internal

    def __enter__(self) -> 'Connection':
        return self

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> None:
        """
        Commit if there was no exception, rollback if there was, and close the connection.
        """
        if self._internal is None:
            return
        try:
            if self._internal.in_transaction():
                if exc_type is None:
                    self._commit_if_possible()
                else:
                    self.rollback()
        finally:
            self.close()

    def _commit_if_possible(self) -> None:
        try:
            self.commit()
        except exceptions.DatabaseError as e:
            if 'transaction is aborted' not in str(e).lower():
                raise
            self.rollback()
            warn("The transaction is rolled back instead of committed, since one of its queries failed",
                 stacklevel=3)

    def __call__(self, *args: Any, **kwargs: Any) -> NoReturn:
        self._check()
        raise TypeError("A connection can't be called, use execute() instead")

    def _check(self) -> 'Internal':
        internal: Internal | None = getattr(self, '_internal', None)
        if not internal or not internal.is_open:
            raise exceptions.ProgrammingError("The connection has been closed, or Connection.__init__() is not called")
        _ = internal.database  # raises an exception if used from the wrong thread
        return internal

    def execute(
            self, query: str,
            args: parameters_type = None,
            cursor: type[Cursor] | None = None,
            paramstyle: str = "qmark"
    ) -> Cursor:
        """
        Execute a SQL query

        This is a nonstandard and SQLite compatible shortcut that creates a cursor object by calling the cursor()
        method, calls the cursor’s execute() method with the parameters given, and returns the cursor.

        Args:
            query: The SQL query to execute
            args:  The optional SQL query arguments
            cursor: An optional Cursor class
            paramstyle: The style of the args, can be qmark, numeric, named, format or pyformat

        Returns:
            A new cursor.
        """
        return self._new_cursor(cursor).execute(query, args, paramstyle)

    def executemany(
            self,
            query: str,
            args_seq: Iterable[Any],
            cursor: type[Cursor] | None = None
    ) -> Cursor:
        """
        Execute a statement for all parameter sequences or mappings found in args_seq.

        This is a nonstandard and SQLite compatible shortcut that creates a cursor object by calling the cursor()
        method, calls the cursor’s executemany() method with the parameters given, and returns the cursor.

        Args:
            query: The SQL query to execute
            args_seq:  The SQL query arguments
            cursor: An optional Cursor class

        Returns:
            A new cursor.
        """
        return self._new_cursor(cursor).executemany(query, args_seq)

    def executescript(self, sql_script: str) -> Cursor:
        """
        Execute multiple SQL statements, separated by a semicolon.
        """
        return self._new_cursor().executescript(sql_script)

    def _new_cursor(self, factory: type[Cursor] | None = None) -> Cursor:
        return self.cursor(factory=factory) if factory else self.cursor()

    def cursor(self, factory: Callable[..., Cursor] | None = None) -> Cursor:
        """
        Create a new cursor.

        Args:
            factory: An optional factory. If supplied, this must be a callable returning an instance of Cursor or its
                     subclasses.

        Returns:
            a new cursor.
        """
        self._check()
        cursor = (factory or Cursor)(self)
        if not issubclass(type(cursor), Cursor):  # an object can lie about its class
            raise TypeError(f"factory must return a cursor, not {type(cursor)}")
        return cursor

    def commit(self) -> None:
        """
        Commit the current transaction.
        """
        internal = self._check()
        if internal.in_transaction() or not internal.get_autocommit():
            internal.query("COMMIT")

    def rollback(self) -> None:
        """
        Roll back the current transaction.
        """
        internal = self._check()
        if internal.in_transaction() or not internal.get_autocommit():
            internal.query("ROLLBACK")
        for cursor in list(self._cursors):
            cursor._on_rollback()

    def close(self) -> None:
        """
        Close the connection. Changes that are not committed are lost.
        """
        internal: Internal | None = getattr(self, '_internal', None)
        if internal:
            internal.close()
        self._internal = None

    @property
    def in_transaction(self) -> bool:
        """
        True if a transaction is active.
        """
        return self._check().in_transaction()

    def set_autocommit(self, value: bool) -> None:
        """
        Set the connection to auto-commit mode.

        Args:
            value: a boolean value
        """
        self._check().set_autocommit(value)

    def set_trace_callback(self, trace_callback: Callable[[str], Any] | None) -> None:
        """
        Register a function that is called with every query a cursor executes, just before the execution. Use None to
        disable this.
        """
        self._check()
        self._trace_callback = trace_callback

    def enable_load_extension(self, enabled: bool = True) -> None:
        """
        Allow the use of load_extension().
        """
        self._check()
        self._load_extension = enabled

    def load_extension(self, path: str | Path) -> None:
        """
        Load a shared library that contains a MonetDB module. The file should be named after the module, so
        lib_example.so or _example.dll for a module named example. Use CREATE FUNCTION .. EXTERNAL NAME to call its
        functions from SQL.
        """
        internal = self._check()
        if not self._load_extension:
            raise exceptions.OperationalError("not authorized, call enable_load_extension(True) first")
        internal.load_extension(Path(path))

    def backup(self, path: str | Path) -> None:
        """
        Write a backup of the database to a new file. Only committed changes are included.

        If the name ends with .tar, .tar.gz, .tar.bz2, .tar.xz or .tar.lz4 the result is an archive with the files of
        the database. Unpack it to use it. This is the fastest method, but it doesn't work for in-memory databases.

        In all other cases the result is a SQL script, use restore() to execute it on an empty database.
        """
        if not isinstance(path, (str, Path)):
            raise TypeError(f"path should be a string or a path, not {type(path)}")
        internal = self._check()
        if internal.in_transaction():
            raise exceptions.OperationalError("Can't make a backup inside a transaction, commit or rollback first")
        path = Path(path).resolve()
        if path.exists():
            raise FileExistsError(f"{path} already exists")
        if path.name.endswith(hot_snapshot_suffixes):
            if self._in_memory:
                raise exceptions.NotSupportedError("An in-memory database has no files, use a name that ends with .sql")
            from monetdbe.monetize import monet_escape
            try:
                internal.query(f"CALL sys.hot_snapshot({monet_escape(path)}, 1)")
            finally:
                self._end_transaction()
        else:
            try:
                with open(path, 'x', encoding='utf-8', newline='\n') as file:
                    file.writelines(line + '\n' for line in self.iterdump())
            except BaseException:
                path.unlink()
                raise

    def restore(self, path: str | Path) -> None:
        """
        Execute a SQL script created by backup(), and commit the result.
        """
        from monetdbe.dump import read_dump

        internal = self._check()
        if internal.in_transaction():
            raise exceptions.OperationalError("Can't restore a backup inside a transaction, commit or rollback first")
        autocommit = internal.get_autocommit()
        internal.set_autocommit(False)
        try:
            with open(path, encoding='utf-8', newline='') as file:
                for statement in read_dump(file):
                    internal.query(statement)
                internal.query('SET SCHEMA "sys"')
            self.commit()
        except BaseException:
            self.rollback()
            raise
        finally:
            internal.set_autocommit(autocommit)

    def iterdump(self) -> Iterator[str]:
        """
        Iterate over the lines of a SQL script that recreates the database.
        """
        from monetdbe.dump import write_dump

        internal = self._check()
        if internal.in_transaction():
            raise exceptions.OperationalError("Can't make a dump inside a transaction, commit or rollback first")
        if internal.get_autocommit():
            internal.query("START TRANSACTION")
        try:
            yield from write_dump(internal)
        finally:
            self._end_transaction()

    def _end_transaction(self) -> None:
        """
        End a transaction we started ourselves, without consequences for the cursors.
        """
        if self._internal and self._internal.in_transaction():
            self._internal.query("ROLLBACK")

    def _not_supported(self, what: str) -> NoReturn:
        self._check()
        raise exceptions.NotSupportedError(f"MonetDBe doesn't support {what}")

    def set_authorizer(self, *args: Any, **kwargs: Any) -> NoReturn:
        self._not_supported("an authorizer")

    def create_collation(self, *args: Any, **kwargs: Any) -> NoReturn:
        self._not_supported("custom collations")

    def create_aggregate(self, *args: Any, **kwargs: Any) -> NoReturn:
        self._not_supported("aggregates in Python")

    def set_progress_handler(self, *args: Any, **kwargs: Any) -> NoReturn:
        self._not_supported("a progress handler")

    def create_function(self, *args: Any, **kwargs: Any) -> NoReturn:
        self._not_supported("functions in Python")

    def read_csv(self, table: str, *args: Any, **kwargs: Any) -> Cursor:
        """
        Create a table from a CSV file. All other arguments are passed to pandas.read_csv().
        """
        return self.cursor().read_csv(table, *args, **kwargs)

    def write_csv(self, table: str, *args: Any, **kwargs: Any) -> str | None:
        """
        Write a table to a CSV file. All other arguments are passed to pandas.DataFrame.to_csv().
        """
        return self.cursor().write_csv(table, *args, **kwargs)

    def append(self, table: str, data: Mapping[str, Any], schema: str = 'sys') -> None:
        """
        Append columns to a table. In contrast to Cursor.insert() this fails if there is no fast way to do it.

        Args:
            table: The name of the table
            data: An array for every column in the table
            schema: The schema of the table
        """
        self.total_changes += self._check().append(table, data, schema)

    def get_columns(self, table: str, schema: str = 'sys') -> list[str]:
        """
        The names of the columns of a table
        """
        return [name for name, _ in self._check().get_columns(table, schema)]

    def get_port(self) -> int | None:
        """
        The port other MonetDB clients can use to connect to this database. None if we don't listen on a port.
        """
        return self._check().get_port()

    # these are required by the python DBAPI
    Warning = exceptions.Warning
    Error = exceptions.Error
    InterfaceError = exceptions.InterfaceError
    DatabaseError = exceptions.DatabaseError
    DataError = exceptions.DataError
    OperationalError = exceptions.OperationalError
    IntegrityError = exceptions.IntegrityError
    InternalError = exceptions.InternalError
    ProgrammingError = exceptions.ProgrammingError
    NotSupportedError = exceptions.NotSupportedError
