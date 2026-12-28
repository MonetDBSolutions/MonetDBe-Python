"""
Binding of Python values to the parameters of a prepared statement.

MonetDB blindly trusts that the memory we pass has the type of the parameter, so a value is only bound if it can be
represented exactly. For all other values the caller should put a literal in the query, so MonetDB takes care of the
conversion, or the error.
"""
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from sys import byteorder
from typing import Any, NamedTuple

from monetdbe._cffi.convert import INT128, decimal_context, millisecond_step
from monetdbe._lowlevel import ffi, lib


class NotExact(Exception):
    """
    This value can't be bound to the parameter.
    """


class ParameterInfo(NamedTuple):
    c_type: int
    sql_type: str
    digits: int
    scale: int


# the lowest value is used to represent NULL
int_types = {
    lib.monetdbe_int8_t: ("int8_t *", 2 ** 7),
    lib.monetdbe_int16_t: ("int16_t *", 2 ** 15),
    lib.monetdbe_int32_t: ("int32_t *", 2 ** 31),
    lib.monetdbe_int64_t: ("int64_t *", 2 ** 63),
}

string_types = {'char', 'varchar', 'clob'}


def _fill_date(struct: Any, value: date) -> None:
    struct.year, struct.month, struct.day = value.year, value.month, value.day


def _fill_time(struct: Any, value: Any, info: ParameterInfo) -> None:
    # MonetDB does support microseconds, but the API we use here doesn't
    if value.microsecond % (1000 * millisecond_step(info)):
        raise NotExact
    struct.hours, struct.minutes, struct.seconds = value.hour, value.minute, value.second
    struct.ms = value.microsecond // 1000


def _prepare_int(value: int, info: ParameterInfo) -> Any:
    if info.c_type == INT128:
        if not -2 ** 127 < value < 2 ** 127:
            raise NotExact
        # MonetDB expects a 128 bit integer to be aligned
        memory = ffi.new("char[]", 32)
        aligned = memory + -int(ffi.cast("uintptr_t", memory)) % 16
        ffi.memmove(aligned, value.to_bytes(16, byteorder, signed=True), 16)  # type: ignore[arg-type]
        return memory, aligned
    ctype, limit = int_types[info.c_type]
    if not -limit < value < limit:
        raise NotExact
    data = ffi.new(ctype, value)
    return data, data


def _prepare(value: Any, info: ParameterInfo) -> Any:
    """
    Returns: something to keep alive while binding, and the pointer to bind.
    """
    type_ = type(value)
    c_type, sql_type = info.c_type, info.sql_type
    data: Any

    if sql_type == 'decimal':
        if type_ is int:
            value = Decimal(value)
        elif type_ is not Decimal or not value.is_finite():
            raise NotExact
        try:
            scaled = decimal_context.scaleb(value, info.scale)
        except InvalidOperation:
            raise NotExact from None
        if scaled != scaled.to_integral_value(context=decimal_context) or abs(scaled) >= 10 ** info.digits:
            raise NotExact
        return _prepare_int(int(scaled), info)

    if type_ is int:
        if sql_type in ('tinyint', 'smallint', 'int', 'bigint', 'hugeint'):
            return _prepare_int(value, info)
        if c_type == lib.monetdbe_double and abs(value) <= 2 ** 53:
            data = ffi.new("double *", value)
            return data, data
    elif type_ is float:
        if c_type == lib.monetdbe_double and abs(value) != float('inf'):
            data = ffi.new("double *", value)
            return data, data
    elif type_ is str:
        if sql_type in string_types and '\0' not in value and (not info.digits or len(value) <= info.digits):
            data = ffi.new("char[]", value.encode())
            return data, data
    elif type_ is bool:
        if c_type == lib.monetdbe_bool:
            data = ffi.new("int8_t *", value)
            return data, data
    elif type_ in (bytes, bytearray, memoryview):
        if c_type == lib.monetdbe_blob:
            content = ffi.new("char[]", bytes(value))
            data = ffi.new("monetdbe_data_blob *", {'size': len(content) - 1, 'data': content})
            return (content, data), data
    elif type_ is datetime:
        if (sql_type == 'timestamp' and not value.tzinfo) or (sql_type == 'timestamptz' and value.tzinfo):
            if value.tzinfo:
                try:
                    value = value.astimezone(timezone.utc)
                except OverflowError:
                    raise NotExact from None
            data = ffi.new("monetdbe_data_timestamp *")
            _fill_date(data.date, value)
            _fill_time(data.time, value, info)
            return data, data
    elif type_ is date:
        if sql_type == 'date':
            data = ffi.new("monetdbe_data_date *")
            _fill_date(data, value)
            return data, data
    elif type_ is time:
        if sql_type == 'time' and not value.tzinfo:
            data = ffi.new("monetdbe_data_time *")
            _fill_time(data, value, info)
            return data, data

    raise NotExact


def bind(statement: Any, value: Any, index: int, info: ParameterInfo) -> None:
    """
    Raises:
        NotExact: if there is a chance that MonetDB would store something else
    """
    from monetdbe._cffi.errors import check_error

    if value is None:
        check_error(lib.monetdbe_bind(statement, ffi.NULL, index))
        return
    keep_alive, data = _prepare(value, info)
    check_error(lib.monetdbe_bind(statement, data, index))
    del keep_alive
