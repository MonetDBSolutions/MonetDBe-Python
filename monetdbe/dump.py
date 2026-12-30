"""
Writing and reading of a database as a SQL script.

MonetDBe has a function to do this (monetdbe_dump_database), but the result is not usable. For example all dates are
written as NULL, and floating point values are rounded to 6 digits.
"""
from collections.abc import Callable, Iterator
from re import DOTALL, IGNORECASE, compile
from typing import TYPE_CHECKING, Any, TextIO

from monetdbe.formatting import split_statements
from monetdbe.monetize import convert, monet_escape, monet_identifier_escape

if TYPE_CHECKING:
    from monetdbe._cffi.internal import Internal

ROWS_PER_STATEMENT = 1000

# the first of the statements that should be executed after inserting the data
_after_data = compile(r'(ALTER (SEQUENCE|TABLE)|CREATE( \w+)* INDEX|COMMENT|GRANT|COMMIT)\b|'
                      r'SET SCHEMA "([^"]|"")*"; *CREATE\s+(OR\s+REPLACE\s+)?TRIGGER\b', IGNORECASE | DOTALL)

# used in the scripts created by mclient, and followed by the data
_copy = compile(r"^COPY\s+(\d+)\s+RECORDS\s+INTO\s.*\sFROM\s+stdin\b.*;\s*$", IGNORECASE)


def _string(value: str) -> str:
    """
    Put everything on a single line, that makes it a lot easier to read the script.
    """
    if '\n' not in value and '\r' not in value:
        return monet_escape(value)
    literal = monet_escape(value).replace('\n', '\\n').replace('\r', '\\r')
    return literal if literal[0] == 'E' else 'E' + literal


def _seconds(value: int) -> str:
    sign, value = '-' if value < 0 else '', abs(value)
    fraction = f".{value % 1000:03d}" if value % 1000 else ""
    return f"interval '{sign}{value // 1000}{fraction}' second"


_formatters: dict[str, Callable[[Any], str]] = {
    'sec_interval': _seconds,
    'day_interval': _seconds,
    'month_interval': lambda value: f"interval '{value}' month",
}


def _dump_table(internal: 'Internal', schema: str, table: str, table_id: int) -> Iterator[str]:
    columns = internal.fetch(f"SELECT name, type FROM sys.columns WHERE table_id = {table_id} ORDER BY number")
    name = f"{monet_identifier_escape(schema)}.{monet_identifier_escape(table)}"
    names = [monet_identifier_escape(column) for column, _ in columns]
    # a string can represent all values, that is not the case for the Python types
    selection = [f"CAST({column} AS STRING)" if type_ in ('date', 'time', 'timetz', 'timestamp', 'timestamptz')
                 else column for column, (_, type_) in zip(names, columns)]
    functions = [_formatters.get(type_, convert) for _, type_ in columns]
    result, _ = internal.query(f"SELECT {', '.join(selection)} FROM {name}")
    assert result
    for start in range(0, result.count, ROWS_PER_STATEMENT):
        literals = []
        for column, function in zip(result.columns, functions):
            literals.append(['NULL' if value is None else _string(value) if isinstance(value, str) else function(value)
                             for value in column.to_list(start, start + ROWS_PER_STATEMENT)])
        rows = ', '.join(f"({', '.join(row)})" for row in zip(*literals))
        yield f"INSERT INTO {name} ({', '.join(names)}) VALUES {rows};"
    result.close()


def write_dump(internal: 'Internal') -> Iterator[str]:
    """
    Iterate over the lines of a script that recreates the database.

    This modifies a table in the sys schema, so should be followed by a rollback.
    """
    statements: list[str] = [
        statement for statement, in internal.fetch("SELECT stmt FROM sys.dump_database(true) ORDER BY o")]
    tables = internal.fetch("SELECT s.name, t.name, t.id FROM sys.tables t JOIN sys.schemas s ON t.schema_id = s.id "
                            "WHERE NOT t.system AND t.type = 0 ORDER BY t.id")
    position = next(i for i, statement in enumerate(statements) if _after_data.match(statement))
    yield from statements[:position]
    for schema, table, table_id in tables:
        yield from _dump_table(internal, schema, table, table_id)
    yield from statements[position:]


def read_dump(file: TextIO) -> Iterator[str]:
    """
    Iterate over the statements in a script. The data that follows on a COPY INTO statement is part of the statement.
    """
    lines: list[str] = []
    for line in file:
        copy = _copy.match(line)
        if copy and not lines:
            data = ''.join(next(file) for _ in range(int(copy.group(1))))
            yield line + data.replace('\r\n', '\n')  # line endings of Windows, those in strings are escaped
            continue
        lines.append(line)
        if line.rstrip().endswith(';'):
            # it might be a semicolon inside a string or function, in that case we need more lines
            statements = split_statements(''.join(lines) + "\n;SELECT 1")
            if statements[-1] == "SELECT 1":
                yield from _without_transaction(statements[:-1])
                lines = []
    yield from _without_transaction(split_statements(''.join(lines)))


def _without_transaction(statements: list[str]) -> Iterator[str]:
    for statement in statements:
        if statement.upper() not in ('START TRANSACTION', 'BEGIN TRANSACTION', 'COMMIT'):
            yield statement + ';'
