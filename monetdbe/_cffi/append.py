"""
Conversion of NumPy arrays to the memory layout MonetDB expects when appending columns.

A value that can't be stored in the column without changing it raises a DataError. Exceptions to this rule are the
rounding of floating point values that are stored in a decimal, real or integer column, and the resolution of
timestamps, which is limited to milliseconds.
"""
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, NamedTuple

import numpy as np

from monetdbe._cffi.convert import (
    INT128,
    ColumnInfo,
    date_dtype,
    decimal_context,
    float_dtypes,
    int128_dtype,
    int_dtypes,
    millisecond_step,
    timestamp_dtype,
)
from monetdbe._lowlevel import ffi, lib
from monetdbe.exceptions import DataError, ProgrammingError


class UnsupportedArray(ProgrammingError):
    """
    There is no conversion for this combination of types. An INSERT statement might work.
    """


class TableColumn(NamedTuple):
    info: ColumnInfo
    null: Any  # only for the types that are stored as a struct


class ColumnBuffer(NamedTuple):
    pointer: Any
    keep_alive: Any


def _not_supported(info: ColumnInfo, dtype: np.dtype) -> ProgrammingError:
    return UnsupportedArray(f"Can't append an array of type '{dtype}' to column '{info.name}' of type "
                            f"'{info.sql_type}'")


def _out_of_range(info: ColumnInfo) -> DataError:
    return DataError(f"A value is out of range for column '{info.name}' of type '{info.sql_type}'")


def _round(values: np.ndarray) -> np.ndarray:
    """
    Round like MonetDB does, half away from zero.
    """
    return np.copysign(np.floor(np.abs(values) + 0.5), values)  # type: ignore[no-any-return]


def _buffer(array: np.ndarray) -> ColumnBuffer:
    array = np.ascontiguousarray(array)
    if array.dtype == int128_dtype and array.ctypes.data % 16:  # MonetDB expects this to be aligned
        memory = np.empty(array.nbytes + 16, dtype=np.uint8)
        offset = -memory.ctypes.data % 16
        aligned = memory[offset:offset + array.nbytes].view(int128_dtype)
        aligned[:] = array
        array = aligned
    return ColumnBuffer(ffi.cast("void *", array.ctypes.data), array)


def split_mask(array: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """
    Returns: the values, and an array that is True for every value that should become a NULL.
    """
    mask = np.zeros(len(array), dtype=bool)
    if isinstance(array, np.ma.MaskedArray):
        mask |= np.ma.getmaskarray(array)  # type: ignore[no-untyped-call]
        array = array.data
    if array.dtype.kind == 'f':
        mask |= np.isnan(array)
    elif array.dtype.kind in 'mM':
        mask |= np.isnat(array)
    elif array.dtype.kind == 'O':
        mask |= np.fromiter((is_null(value) for value in array), dtype=bool, count=len(array))
    elif array.dtype.kind == 'T' and hasattr(array.dtype, 'na_object'):
        mask |= np.fromiter((value is array.dtype.na_object or value != value for value in array),
                            dtype=bool, count=len(array))
    return array, mask


def is_null(value: Any) -> bool:
    """
    True for None, NaN, NaT, pandas.NA and numpy.ma.masked
    """
    if value is None or value is np.ma.masked:
        return True
    try:
        return bool(value != value)
    except (TypeError, ValueError):  # the truth value of pandas.NA is ambiguous
        return type(value).__name__ == 'NAType'


def infer(values: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """
    Find a better type for an array of objects.
    """
    used = values[~mask]
    kinds = {type(value) for value in used}
    if not kinds:
        return np.zeros(len(values), dtype=np.int8)
    for types, dtype in (((bool, np.bool_), bool), ((int, np.integer), np.int64),
                         ((float, int, np.integer, np.floating), np.float64), ((str,), None)):
        if all(issubclass(kind, types) for kind in kinds):  # type: ignore[arg-type]
            if dtype is None or (dtype is not bool and bool in kinds):
                break
            try:
                result = np.zeros(len(values), dtype=dtype)
                result[~mask] = used
                if dtype is np.float64 and any(result[~mask] != used):
                    break  # not exact
                return result
            except OverflowError:
                break
    return values


def _fill_int128(info: ColumnInfo, values: list[int], mask: np.ndarray) -> ColumnBuffer:
    result = np.empty(len(values), dtype=int128_dtype)
    limit = 2 ** 127
    if any(not -limit < value < limit for value in values):
        raise _out_of_range(info)
    result['lo'] = np.array([value & (2 ** 64 - 1) for value in values], dtype=np.uint64)
    result['hi'] = np.array([value >> 64 for value in values], dtype=np.int64)
    result['lo'][mask], result['hi'][mask] = 0, np.iinfo(np.int64).min
    return _buffer(result)


def _fill_int(info: ColumnInfo, values: np.ndarray, mask: np.ndarray) -> ColumnBuffer:
    kind = values.dtype.kind
    if kind not in 'biuf' and not (kind == 'O' and all(isinstance(v, (int, np.integer)) for v in values[~mask])):
        raise _not_supported(info, values.dtype)
    if kind == 'O' or info.c_type == INT128:
        if kind == 'f' and np.any(np.isinf(values[~mask])):
            raise _out_of_range(info)
        values = _round(values) if kind == 'f' else values
        integers = [0 if null else int(value) for value, null in zip(values.tolist(), mask.tolist())]
        if info.c_type == INT128:
            return _fill_int128(info, integers, mask)
        if any(not -2 ** 63 <= value < 2 ** 63 for value in integers):
            raise _out_of_range(info)
        values = np.array(integers, dtype=np.int64)
    dtype = int_dtypes[info.c_type]
    limits = np.iinfo(dtype)
    if kind == 'f':
        values = _round(values.astype(np.float64))
    used = values[~mask]
    # the lowest value represents a NULL. The upper limit can't always be represented by a float, hence the strange test
    if len(used) and kind != 'b':
        if kind == 'f':
            valid = used.min() > limits.min and used.max() < float(limits.max) + (dtype.itemsize < 8)
        else:
            valid = int(used.min()) > limits.min and int(used.max()) <= limits.max
        if not valid:
            raise _out_of_range(info)
    result = np.full(len(values), limits.min, dtype=dtype)
    result[~mask] = used
    return _buffer(result)


def _fill_decimal(info: ColumnInfo, values: np.ndarray, mask: np.ndarray) -> ColumnBuffer:
    kind, used = values.dtype.kind, values[~mask]
    if kind not in 'iuf' and not (
            kind == 'O' and all(isinstance(v, (int, float, Decimal, np.integer, np.floating)) for v in used)):
        raise _not_supported(info, values.dtype)
    if kind == 'f' and np.any(np.isinf(used)):
        raise _out_of_range(info)

    limit = 10 ** info.digits
    if kind in 'iuf' and info.digits <= 15 and info.c_type != INT128:
        # everything fits in the exact range of a double
        scaled = _round(used.astype(np.float64) * 10.0 ** info.scale)
        if len(used) and np.abs(scaled).max() >= limit:
            raise _out_of_range(info)
        dtype = int_dtypes[info.c_type]
        result = np.full(len(values), np.iinfo(dtype).min, dtype=dtype)
        result[~mask] = scaled
        return _buffer(result)

    integers = [0] * len(values)
    for i, value in zip(np.flatnonzero(~mask).tolist(), used.tolist()):
        if not isinstance(value, Decimal):
            value = Decimal(repr(float(value))) if isinstance(value, (float, np.floating)) else Decimal(int(value))
        if not value.is_finite() or value.adjusted() > 40:
            raise _out_of_range(info)
        integers[i] = int(decimal_context.scaleb(value, info.scale).to_integral_value(ROUND_HALF_UP))
        if abs(integers[i]) >= limit:
            raise _out_of_range(info)
    if info.c_type == INT128:
        return _fill_int128(info, integers, mask)
    result = np.array(integers, dtype=int_dtypes[info.c_type])
    result[mask] = np.iinfo(result.dtype).min
    return _buffer(result)


def _fill_float(info: ColumnInfo, values: np.ndarray, mask: np.ndarray) -> ColumnBuffer:
    used = values[~mask]
    if values.dtype.kind not in 'biuf' and not (
            values.dtype.kind == 'O' and all(isinstance(v, (int, float, Decimal, np.number)) for v in used)):
        raise _not_supported(info, values.dtype)
    result = np.full(len(values), np.nan, dtype=float_dtypes[info.c_type])
    try:
        with np.errstate(over='ignore'):
            result[~mask] = used
    except OverflowError:
        raise _out_of_range(info) from None
    if np.any(np.isinf(result)):
        raise _out_of_range(info)
    return _buffer(result)


def _fill_bool(info: ColumnInfo, values: np.ndarray, mask: np.ndarray) -> ColumnBuffer:
    if values.dtype.kind not in 'biu':
        raise _not_supported(info, values.dtype)
    if np.any((values != 0) & (values != 1) & ~mask):
        raise _out_of_range(info)
    result = values.astype(np.int8)
    result[mask] = np.iinfo(np.int8).min
    return _buffer(result)


def _fill_string(info: ColumnInfo, values: np.ndarray, mask: np.ndarray) -> ColumnBuffer:
    if values.dtype.kind not in 'UTO':
        raise _not_supported(info, values.dtype)
    strings: list[Any] = values.tolist()
    if values.dtype.kind != 'U':
        strings = ['' if null else value for value, null in zip(strings, mask.tolist())]
        if not all(isinstance(value, str) for value in strings):
            raise _not_supported(info, values.dtype)
    if info.digits and strings:
        if any(len(value) > info.digits for value, null in zip(strings, mask.tolist()) if not null):
            raise DataError(f"A value is too long for column '{info.name}' of type "
                            f"'{info.sql_type}({info.digits})'")
    joined = '\0'.join(strings).encode()
    if strings and joined.count(b'\0') != len(strings) - 1:
        raise DataError("MonetDB doesn't support null characters in a string")
    memory = ffi.new("char[]", joined)
    pointers = ffi.new("char *[]", max(len(strings), 1))
    mask = np.ascontiguousarray(mask)
    lib.mbe_split_strings(pointers, len(strings), memory, ffi.cast("char *", mask.ctypes.data))
    return ColumnBuffer(pointers, (pointers, memory))


def _datetimes(info: ColumnInfo, values: np.ndarray, mask: np.ndarray, unit: str) -> np.ndarray:
    if values.dtype.kind == 'O' and len(values[~mask]):
        from datetime import date, datetime
        used = values[~mask]
        types: tuple[type, ...] = (date, datetime, np.datetime64)
        if not all(isinstance(v, types) and getattr(v, 'tzinfo', None) is None for v in used):
            raise _not_supported(info, values.dtype)
        result = np.full(len(values), np.datetime64('NaT', 'us'), dtype='datetime64[us]')
        result[~mask] = used.astype('datetime64[us]')
        values = result
    elif values.dtype.kind != 'M' and not mask.all():
        raise _not_supported(info, values.dtype)
    elif values.dtype.kind != 'M':
        values = np.full(len(values), np.datetime64('NaT', 'ms'), dtype='datetime64[ms]')
    if len(values[~mask]):
        years = values[~mask].astype('datetime64[Y]').astype(np.int64) + 1970
        if years.min() < -4712 or years.max() > 32767:
            raise _out_of_range(info)
    # what numpy does for conversions to a lower resolution differs per version for values before 1970, so be explicit
    source = values.astype(f'datetime64[{unit}]')
    return source - (source > values) * np.timedelta64(1, unit)  # type: ignore[call-overload, no-any-return]


def _fill_date_fields(result: np.ndarray, days: np.ndarray, prefix: str) -> None:
    months = days.astype('datetime64[M]')
    month_numbers = months.astype(np.int64)
    result[prefix + 'year'] = month_numbers // 12 + 1970
    result[prefix + 'month'] = month_numbers % 12 + 1
    result[prefix + 'day'] = (days - months.astype('datetime64[D]')).astype(np.int64) + 1


def _fill_time_fields(result: np.ndarray, milliseconds: np.ndarray, prefix: str) -> None:
    seconds, result[prefix + 'ms'] = milliseconds // 1000, milliseconds % 1000
    minutes, result[prefix + 'seconds'] = seconds // 60, seconds % 60
    result[prefix + 'hours'], result[prefix + 'minutes'] = minutes // 60, minutes % 60


def _fill_date(column: TableColumn, values: np.ndarray, mask: np.ndarray) -> ColumnBuffer:
    result = np.zeros(len(values), dtype=date_dtype)
    days = _datetimes(column.info, values, mask, 'D')
    days[mask] = np.datetime64(0, 'D')
    _fill_date_fields(result, days, '')
    result[mask] = column.null
    return _buffer(result)


def _fill_timestamp(column: TableColumn, values: np.ndarray, mask: np.ndarray) -> ColumnBuffer:
    result = np.zeros(len(values), dtype=timestamp_dtype)
    timestamps = _datetimes(column.info, values, mask, 'ms')
    timestamps[mask] = np.datetime64(0, 'ms')
    step = millisecond_step(column.info)
    total = (timestamps.astype(np.int64) + step // 2) // step * step
    days = total // 86400000
    _fill_date_fields(result, days.astype('datetime64[D]'), 'date_')
    _fill_time_fields(result, total - days * 86400000, 'time_')
    result[mask] = column.null
    return _buffer(result)



def fill_column(column: TableColumn, array: np.ndarray) -> ColumnBuffer:
    """
    Convert an array to a buffer that can be passed to monetdbe_append.

    Raises:
        UnsupportedArray: If there is no conversion for this combination of types.
        DataError: If a value can't be stored in this column.
    """
    info = column.info
    values, mask = split_mask(array)
    if values.dtype.kind == 'O':
        values = infer(values, mask)
    if mask.all() and info.c_type != lib.monetdbe_blob and info.sql_type != 'json':
        # the type doesn't matter if there are no values
        kind: Any = {lib.monetdbe_str: np.str_, lib.monetdbe_date: 'datetime64[D]',
                lib.monetdbe_timestamp: 'datetime64[ms]'}.get(info.c_type, np.int8)
        if len(values):
            values = np.zeros(len(values), dtype=kind)

    if info.sql_type == 'decimal':
        return _fill_decimal(info, values, mask)
    if info.sql_type in ('tinyint', 'smallint', 'int', 'bigint', 'hugeint'):
        return _fill_int(info, values, mask)
    if info.c_type in float_dtypes:
        return _fill_float(info, values, mask)
    if info.c_type == lib.monetdbe_bool:
        return _fill_bool(info, values, mask)
    if info.sql_type in ('char', 'varchar', 'clob'):
        return _fill_string(info, values, mask)
    if info.sql_type == 'date':
        return _fill_date(column, values, mask)
    if info.sql_type == 'timestamp':
        return _fill_timestamp(column, values, mask)
    raise _not_supported(info, array.dtype)
