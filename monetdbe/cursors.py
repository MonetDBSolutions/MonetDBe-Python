"""
This module contains the monetdbe cursor class.
"""
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import timedelta
from itertools import chain, repeat
from re import compile
from typing import (
    TYPE_CHECKING,
    Any,
    NamedTuple,
    Optional,
    Union,
)
from warnings import warn

import numpy as np

from monetdbe.converters import PARSE_COLNAMES, PARSE_DECLTYPES, converters
from monetdbe.exceptions import InterfaceError, NotSupportedError, OperationalError, ProgrammingError
from monetdbe.formatting import (
    first_word,
    format_query,
    is_simple_insert,
    parameters_type,
    paramstyles,
    split_statements,
)
from monetdbe.monetize import adapt, monet_identifier_escape

if TYPE_CHECKING:
    from pandas import DataFrame

    from monetdbe._cffi.internal import Internal, Result, Statement
    from monetdbe.connection import Connection

# the number of rows that is converted to Python objects at once
FIRST_CHUNK = 64
MAX_CHUNK = 65536

# the names users might have registered a converter for, for every name MonetDB uses
type_aliases: dict[str, tuple[str, ...]] = {
    'BIGINT': ('BIGINT',),
    'BLOB': ('BLOB', 'BINARY LARGE OBJECT'),
    'BOOLEAN': ('BOOLEAN', 'BOOL'),
    'CHAR': ('CHAR', 'CHARACTER'),
    'CLOB': ('CLOB', 'STRING', 'TEXT'),
    'DECIMAL': ('DECIMAL', 'NUMERIC', 'DEC'),
    'DOUBLE': ('DOUBLE', 'FLOAT', 'DOUBLE PRECISION'),
    'INT': ('INT', 'INTEGER'),
    'TIMESTAMPTZ': ('TIMESTAMPTZ', 'TIMESTAMP WITH TIME ZONE'),
    'TIMETZ': ('TIMETZ', 'TIME WITH TIME ZONE'),
    'VARCHAR': ('VARCHAR', 'STRING', 'TEXT', 'CHARACTER VARYING'),
}

_column_name = compile(r"^(.*?)\s*\[([^\]]*)\]\s*$")


class Description(NamedTuple):
    name: str
    type_code: str
    display_size: int | None
    internal_size: int | None
    precision: int | None
    scale: int | None
    null_ok: bool | None


def _to_bytes(value: Any) -> bytes:
    """
    The representation of a value that is passed to a converter.
    """
    if isinstance(value, bytes):
        return value
    if isinstance(value, bool):
        return b'1' if value else b'0'
    return str(value).encode()


def _pandas_to_numpy(series: Any) -> np.ndarray:
    """
    Convert a Pandas series to an array with a mask for the missing values.
    """
    dtype = series.dtype
    if isinstance(dtype, np.dtype):
        return series.to_numpy()
    mask = series.isna().to_numpy()
    if hasattr(dtype, 'categories'):
        series, dtype = series.astype(dtype.categories.dtype), dtype.categories.dtype
    if hasattr(dtype, 'tz') or dtype.kind not in 'biuf':
        values = series.astype(object).to_numpy()
    else:  # a type that supports missing values
        values = series.to_numpy(dtype=getattr(dtype, 'numpy_dtype', None), na_value=dtype.type(0))
    return np.ma.masked_array(values, mask=mask)  # type: ignore[no-untyped-call, no-any-return]


def _to_arrays(values: Any) -> dict[str, np.ndarray]:
    """
    Convert a DataFrame or a mapping of columns.
    """
    result = {}
    is_frame = hasattr(values, 'columns')
    for name, column in values.items():
        if not isinstance(name, str) and not is_frame:
            raise ProgrammingError(f"A column name should be a string, not {type(name)}")
        if hasattr(column, 'to_numpy') and hasattr(column, 'isna'):
            array = _pandas_to_numpy(column)
        elif isinstance(column, np.ndarray):
            array = column
        else:
            array = np.asarray(column)
            if array.dtype.kind == 'S' or (
                    array.dtype.kind == 'U' and not all(isinstance(value, str) for value in column)):
                # numpy strips null characters from bytes, and converted for example a None to 'None'
                array = np.array(column, dtype=object)
        if str(name) in result:
            raise ProgrammingError(f"Column name '{name}' is used more than once")
        result[str(name)] = array
    return result


def _to_objects(array: np.ndarray) -> list[Any]:
    """
    Convert an array to a list of Python objects.
    """
    if array.dtype.kind == 'M' and np.datetime_data(array.dtype)[0] in ('h', 'm', 'ns', 'ps', 'fs', 'as'):
        array = array.astype('datetime64[us]')  # otherwise we get integers
    elif array.dtype.kind == 'm':
        array = array.astype('timedelta64[us]')
    return array.tolist()  # type: ignore[no-any-return]


def _column_type(name: str, array: np.ndarray) -> str:
    """
    The best SQL type to store this array in.
    """
    from monetdbe._cffi.append import infer, split_mask

    kind = array.dtype.kind
    if kind == 'O':
        values, mask = split_mask(array)
        array = infer(values, mask)
        kind = array.dtype.kind
        if kind == 'O':
            from datetime import date, datetime
            from decimal import Decimal
            used = values[~mask]
            for types, sql_type in ((datetime, 'TIMESTAMP'), (date, 'DATE'), (timedelta, 'INTERVAL SECOND'),
                                    ((bytes, bytearray, memoryview), 'BLOB')):
                if all(isinstance(value, types) for value in used):  # type: ignore[arg-type]
                    if sql_type == 'TIMESTAMP' and any(value.tzinfo for value in used):
                        return 'TIMESTAMP WITH TIME ZONE'
                    return sql_type
            if all(isinstance(value, Decimal) and value.is_finite() for value in used):
                scale = max(max(-int(value.as_tuple().exponent), 0) for value in used)
                digits = max(value.adjusted() + 1 for value in used)
                if scale + max(digits, 1) <= 18:
                    return f'DECIMAL(18, {scale})'
                return f'DECIMAL(38, {scale})'
            return 'STRING'
        if mask.all():
            return 'STRING'
    if kind == 'b':
        return 'BOOLEAN'
    if kind in 'iu':
        size = array.dtype.itemsize * (2 if kind == 'u' else 1)
        return {1: 'TINYINT', 2: 'SMALLINT', 4: 'INT'}.get(size, 'BIGINT')
    if kind == 'f':
        return 'REAL' if array.dtype.itemsize <= 4 else 'DOUBLE'
    if kind in 'UT':
        return 'STRING'
    if kind == 'M':
        return 'DATE' if np.datetime_data(array.dtype)[0] in 'YMWD' else 'TIMESTAMP'
    if kind == 'm':
        return 'INTERVAL SECOND'
    if kind == 'S':
        return 'BLOB'
    raise NotSupportedError(f"Unsupported dtype '{array.dtype}' for column '{name}'")


class Cursor:
    """
    Use a cursor to execute queries and to fetch the result. Every cursor has its own result.
    """

    def __init__(self, con: 'Connection'):
        from monetdbe.connection import Connection
        if not isinstance(con, Connection):
            raise TypeError(f"con should be a Connection, not {type(con)}")

        self.connection: Connection | None = None
        self._result: Result | None = None
        self._rows: Iterator[Any] | None = None
        self._exhausted = False
        self._reset_by_rollback = False

        self.connection = con
        self.arraysize = 1  # the default number of rows for fetchmany()
        self.rowcount = -1
        self.lastrowid: int | None = None
        self.description: list[Description] | None = None
        self.row_factory: Callable | None = None
        con._cursors.add(self)

    def __enter__(self) -> 'Cursor':
        return self

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> None:
        self.close()

    def __iter__(self) -> Iterator[Any]:
        self._check_connection()
        return self

    def __next__(self) -> Any:
        row = self.fetchone()
        if row is None and self._exhausted:
            raise StopIteration
        return row

    def _check_connection(self) -> 'Connection':
        """
        Check if we are attached to an open connection

        Raises:
            ProgrammingError: if this is not the case
        """
        connection: Connection | None = getattr(self, 'connection', None)
        if not connection:
            raise ProgrammingError("The cursor has been closed, or Cursor.__init__() is not called")
        connection._check()
        return connection

    def _check_result(self) -> 'Result':
        """
        Check if an operation has been executed and a result is available.

        Raises:
            ProgrammingError: if no result is available.
        """
        self._check_connection()
        self._check_rollback()
        if not self._result:
            raise ProgrammingError("fetching data but no query executed, or the query didn't return a result")
        return self._result

    def _check_rollback(self) -> None:
        if self._reset_by_rollback:
            raise InterfaceError("The transaction has been rolled back, execute the query again")

    def _on_rollback(self) -> None:
        """
        Called by the connection. What we didn't fetch yet might never have existed.
        """
        if self._result and not self._exhausted:
            self._reset_by_rollback = True

    def _reset(self) -> None:
        """
        Forget about the previous query.
        """
        result, self._result = getattr(self, '_result', None), None
        if result:
            result.close()
        self._rows = None
        self._exhausted = False
        self._reset_by_rollback = False
        self.description = None
        self.rowcount = -1

    def _query(self, connection: 'Connection', query: str) -> tuple[Optional['Result'], int]:
        internal: Internal = connection._check()
        if connection._trace_callback:
            connection._trace_callback(query)
        return internal.query(query)

    def execute(
            self,
            operation: str,
            parameters: parameters_type = None,
            paramstyle: str = "qmark"
    ) -> 'Cursor':
        """
        Execute a single SQL statement.

        Args:
            operation: the query you want to execute
            parameters: the values for the placeholders in the query. A sequence, or a mapping if the placeholders are
                        named.
            paramstyle: the style of the placeholders, can be qmark (?), numeric (:1), named (:name), format (%s) or
                        pyformat (%(name)s). If there are no placeholders in this style we try the others.

        Returns:
            the cursor object itself

        Raises:
            OperationalError: if the execution failed
        """
        if paramstyle not in paramstyles:
            raise ValueError(f"Unknown paramstyle {paramstyle}")
        connection = self._check_connection()
        statement = self._single_statement(operation)
        self._reset()
        self._store(connection, *self._query(connection, format_query(statement, parameters, paramstyle)))
        return self

    @staticmethod
    def _single_statement(operation: str) -> str:
        if not isinstance(operation, str):
            raise TypeError(f"operation should be a string, not {type(operation)}")
        if '\0' in operation:
            raise ValueError("MonetDB doesn't support null characters in a query")
        statements = split_statements(operation)
        if not statements:
            raise OperationalError("Empty query")
        if len(statements) > 1:
            raise ProgrammingError("Only one statement can be executed at a time, use executescript() instead")
        word = first_word(statements[0])
        if word in ('EXPLAIN', 'PLAN'):
            # MonetDBe throws the output away, or prints it on the console
            raise NotSupportedError(f"The embedded version of MonetDB doesn't support {word}")
        return statements[0]

    def _store(self, connection: 'Connection', result: Optional['Result'], affected_rows: int) -> None:
        """
        Process the result of a query
        """
        self.rowcount = affected_rows
        if not result:
            return
        if result.last_id != -1:
            self.lastrowid = result.last_id
        if result.columns:
            self.rowcount = result.count
            self._result = result
            self.description = self._describe(connection, result)
        else:
            connection.total_changes += max(affected_rows, 0)
            result.close()

    @staticmethod
    def _describe(connection: 'Connection', result: 'Result') -> list[Description]:
        description = []
        for column in result.columns:
            info, name = column.info, column.info.name
            if connection._detect_types & PARSE_COLNAMES:
                match = _column_name.match(name)
                name = match.group(1) if match else name
            description.append(Description(
                name=name,
                type_code=info.sql_type,
                display_size=None,
                internal_size=column.internal_size,
                precision=info.digits or None,
                scale=info.scale if info.sql_type == 'decimal' else None,
                null_ok=None,
            ))
        return description

    def executemany(self, operation: str, seq_of_parameters: Iterable[Any]) -> 'Cursor':
        """
        Execute a statement for all parameter sequences or mappings found in seq_of_parameters.

        Args:
            operation: the SQL statement to execute, anything but a SELECT
            seq_of_parameters: an iterator or iterable containing the parameters
        """
        connection = self._check_connection()
        statement = self._single_statement(operation)
        if first_word(statement) in ('SELECT', 'WITH', 'VALUES', 'TABLE'):
            raise ProgrammingError("executemany() can only be used for statements that don't return a result")

        iterator: Iterator[Any]
        if hasattr(seq_of_parameters, '__iter__'):
            iterator = iter(seq_of_parameters)
        elif hasattr(seq_of_parameters, '__next__'):  # an incomplete iterator
            iterator = map(next, repeat(seq_of_parameters))  # type: ignore[arg-type]
        else:
            raise TypeError(f"seq_of_parameters should be iterable, not {type(seq_of_parameters)}")

        self._reset()
        simple = is_simple_insert(statement) and not connection._trace_callback
        total = 0
        known = True
        prepared: Statement | None = None
        try:
            for index, parameters in enumerate(iterator):
                affected_rows = None
                if simple and index and isinstance(parameters, (list, tuple)):
                    # A prepared statement is a lot faster, but not all values can be used as parameter.
                    if not prepared:
                        prepared = connection._check().prepare(statement)
                    affected_rows = self._execute_prepared(prepared, parameters)
                if affected_rows is None:
                    self._store(connection, *self._query(connection, format_query(statement, parameters)))
                    affected_rows = self.rowcount
                else:
                    connection.total_changes += affected_rows
                known = known and affected_rows >= 0
                total += affected_rows
        finally:
            if prepared:
                prepared.close()
        self._reset()
        self.rowcount = total if known else -1
        return self

    @staticmethod
    def _execute_prepared(statement: 'Statement', parameters: Sequence[Any]) -> int | None:
        """
        Returns: The number of affected rows, or None if these parameters can't be used in a prepared statement.
        """
        from monetdbe._cffi.bind import NotExact

        if len(parameters) != len(statement.parameters):
            return None  # this will result in the proper exception
        try:
            statement.bind([adapt(value) for value in parameters])
        except NotExact:
            return None
        return statement.execute()

    def close(self) -> None:
        """
        Close the cursor. It can't be used after this.
        """
        if self.connection and self.connection._internal:
            self.connection._check()  # raises an exception if used from the wrong thread
        self._reset()
        self.connection = None

    def executescript(self, sql_script: str) -> 'Cursor':
        """
        This is a nonstandard convenience and SQLite compatibility method for executing multiple SQL statements at once.

        Args:
            sql_script: A string containing one or more SQL statements, split by ;
        """
        self._check_connection()
        if not isinstance(sql_script, str):
            raise ValueError("script argument must be unicode.")
        for query in split_statements(sql_script):
            self.execute(query)
        return self

    def create(self, table: str, values: Union['DataFrame', Mapping[str, Any]],
               schema: str | None = None) -> 'Cursor':
        """
        Creates a table from a set of values or a pandas DataFrame.

        Args:
            table: The name of the new table
            values: A pandas DataFrame or a dictionary of columns
            schema: The SQL schema to use. If no schema is specified, the "sys" schema is used.
        """
        # note: this is a backwards compatibility function with monetdblite
        self._check_connection()
        schema = schema or "sys"
        arrays = _to_arrays(values)
        columns = ', '.join(f"{monet_identifier_escape(name)} {_column_type(name, array)}"
                            for name, array in arrays.items())
        self.execute(f"CREATE TABLE {monet_identifier_escape(schema)}.{monet_identifier_escape(table)} ({columns})")
        self.insert(table, arrays, schema=schema)
        return self

    def _insert_slow(self, table: str, data: Mapping[str, np.ndarray], schema: str) -> None:
        columns = ', '.join(monet_identifier_escape(name) for name in data)
        placeholders = ', '.join('?' * len(data))
        self.executemany(
            f"INSERT INTO {monet_identifier_escape(schema)}.{monet_identifier_escape(table)} ({columns}) "
            f"VALUES ({placeholders})", zip(*[_to_objects(array) for array in data.values()]))

    def insert(self, table: str, values: Union['DataFrame', Mapping[str, Any]], schema: str = 'sys') -> 'Cursor':
        """
        Inserts a set of values into the specified table.

        Args:
            table: The table to insert into
            values: The values. must be either a pandas DataFrame or a dictionary of columns.
            schema: The SQL schema to use. If no schema is specified, the "sys" schema is used.
        """
        from monetdbe._cffi.append import UnsupportedArray

        connection = self._check_connection()
        arrays = _to_arrays(values)
        self._reset()
        try:
            count = connection._check().append(table=table, data=arrays, schema=schema)
        except UnsupportedArray as e:
            warn(f"{e}. Falling back to regular insert, which is a lot slower", stacklevel=2)
            self._insert_slow(table, arrays, schema)
        else:
            self.rowcount = count
            connection.total_changes += count
        return self

    def setoutputsize(self, *args: Any, **kwargs: Any) -> None:
        """
        This method would normally set a column buffer size for fetching of large columns.

        MonetDBe-Python does not require this, so calling this function has no effect.
        """

    def setinputsizes(self, *args: Any, **kwargs: Any) -> None:
        """
        This method would normally be used before the .execute*() method is invoked to reserve memory.

        MonetDBe-Python does not require this, so calling this function has no effect.
        """

    def commit(self) -> 'Cursor':
        """
        Commit the current pending transaction.

        Returns:
            the current cursor
        """
        self._check_connection().commit()
        return self

    def transaction(self) -> 'Cursor':
        """
        Start a new transaction

        Returns:
            the current cursor
        """
        return self.execute("BEGIN TRANSACTION")

    def scroll(self, count: int, mode: str = 'relative') -> None:
        """
        Scroll the cursor in the result set to a new position according to mode.

        We dont support scrolling, since the full result is available.
        """
        raise NotSupportedError("scrolling is not supported")

    def _converters(self, connection: 'Connection', result: 'Result') -> list[Callable[[Any], Any] | None]:
        """
        The function to apply to all values that are not NULL, for every column.
        """
        functions: list[Callable[[Any], Any] | None] = []
        text_factory = connection.text_factory
        for column in result.columns:
            sql_type = column.info.sql_type.upper()
            names: list[str] = []
            if connection._detect_types & PARSE_COLNAMES:
                match = _column_name.match(column.info.name)
                if match:
                    names.append(match.group(2).upper())
            if connection._detect_types & PARSE_DECLTYPES:
                names.extend(type_aliases.get(sql_type, (sql_type,)))
            converter = next((converters[name] for name in names if name in converters), None)
            if converter:
                functions.append(lambda value, converter=converter: converter(_to_bytes(value)))  # type: ignore[misc]
            elif text_factory and text_factory is not str and column.is_text:
                if text_factory in (bytes, bytearray):
                    functions.append(lambda value: text_factory(value.encode()))
                else:
                    functions.append(text_factory)
            else:
                functions.append(None)
        return functions

    def _chunks(self) -> Iterator[Iterator[Any]]:
        """
        Convert the result to rows, a part at a time.
        """
        result, connection = self._result, self.connection
        assert result and connection
        functions = self._converters(connection, result)
        factory = self.row_factory or connection.row_factory
        start, size = 0, FIRST_CHUNK
        while start < result.count and result.columns:
            columns: list[list[Any]] = []
            for column, function in zip(result.columns, functions):
                values = column.to_list(start, start + size)
                if function:
                    values = [None if value is None else function(value) for value in values]
                columns.append(values)
            rows: Iterator[Any] = zip(*columns)
            if factory:
                rows = (factory(self, row) for row in rows)
            yield rows
            start, size = start + size, min(size * 4, MAX_CHUNK)

    def _iterate(self) -> Iterator[Any]:
        self._check_connection()
        self._check_rollback()
        if not self._result:
            return iter(())
        if self._rows is None:
            self._rows = chain.from_iterable(self._chunks())
        return self._rows

    def fetchone(self) -> Any | None:
        """
        Fetch the next row of a query result set, returning a single tuple, or None when no more data is available.
        """
        for row in self._iterate():
            return row
        self._exhausted = True
        return None

    def fetchmany(self, size: int | None = None) -> list[Any]:
        """
        Fetch the next set of rows of a query result, returning a list of tuples. An empty sequence is returned when
        no more rows are available.

        args:
            size: The number of rows to fetch, the default is arraysize. Fewer rows may be returned.
        """
        size = self.arraysize if size is None else size
        rows: list[Any] = []
        if size <= 0:
            return rows
        for row in self._iterate():
            rows.append(row)
            if len(rows) == size:
                return rows
        self._exhausted = True
        return rows

    def fetchall(self) -> list[Any]:
        """
        Fetch all (remaining) rows of a query result, returning them as a list of tuples.
        """
        rows = list(self._iterate())
        self._exhausted = True
        return rows

    def fetchnumpy(self, fixed_width_strings: bool = True) -> dict[str, np.ndarray]:
        """
        Fetch the complete result as a dictionary of masked NumPy arrays. All NULL values are masked.

        If a column name is used more than once a number is added to the name.

        Args:
            fixed_width_strings: By default all strings in an array use as much memory as the longest one. Set this to
                                 False to get an array of Python strings.
        """
        result = self._check_result()
        arrays: dict[str, np.ndarray] = {}
        assert self.description
        for column, description in zip(result.columns, self.description):
            name, number = description.name, 1
            while name in arrays:
                number += 1
                name = f"{description.name}_{number}"
            arrays[name] = column.to_numpy(fixed_width_strings)
        self._exhausted = True
        return arrays

    def fetchdf(self) -> 'DataFrame':
        """
        Fetch the complete result as a Pandas DataFrame.
        """
        result = self._check_result()
        pd = import_pandas()
        df = pd.DataFrame(self.fetchnumpy(fixed_width_strings=False), copy=False)
        assert self.description
        for name, column in zip(df.columns, result.columns):
            if column.info.sql_type == 'timestamptz':
                df[name] = df[name].dt.tz_localize('UTC').dt.tz_convert(column.timezone)
        df.columns = pd.Index([column.name for column in self.description])
        return df

    def read_csv(self, table: str, *args: Any, **kwargs: Any) -> 'Cursor':
        """
        Create a table from a CSV file. All other arguments are passed to pandas.read_csv().
        """
        return self.create(table=table, values=import_pandas().read_csv(*args, **kwargs))

    def write_csv(self, table: str, *args: Any, **kwargs: Any) -> str | None:
        """
        Write a table to a CSV file. All other arguments are passed to pandas.DataFrame.to_csv().
        """
        return self.execute(f"select * from {table}").fetchdf().to_csv(*args, **kwargs)  # type: ignore[no-any-return]


def import_pandas() -> Any:
    try:
        import pandas
    except ImportError as e:
        raise ImportError("This function requires Pandas, install it with: pip install monetdbe[pandas]") from e
    return pandas
