"""
Conversion of the columns in a MonetDB result to Python and NumPy.
"""
from datetime import datetime, time, timedelta, timezone, tzinfo
from decimal import Context, Decimal
from re import sub
from sys import byteorder
from typing import Any, NamedTuple
from warnings import warn

import numpy as np

from monetdbe._lowlevel import ffi, lib
from monetdbe.exceptions import DataError

INT128 = lib.mbe_int128_type()  # -1 if not supported by the MonetDB we use

int_dtypes: dict[int, np.dtype] = {
    lib.monetdbe_int8_t: np.dtype(np.int8),
    lib.monetdbe_int16_t: np.dtype(np.int16),
    lib.monetdbe_int32_t: np.dtype(np.int32),
    lib.monetdbe_int64_t: np.dtype(np.int64),
}

float_dtypes: dict[int, np.dtype] = {
    lib.monetdbe_float: np.dtype(np.float32),
    lib.monetdbe_double: np.dtype(np.float64),
}


def _struct_dtype(name: str, fields: list[tuple[str, Any]]) -> np.dtype:
    return np.dtype({
        'names': [field.replace('.', '_') for field, _ in fields],
        'formats': [format for _, format in fields],
        'offsets': [ffi.offsetof(name, *field.split('.')) for field, _ in fields],
        'itemsize': ffi.sizeof(name),
    })  # type: ignore[call-overload]


date_dtype = _struct_dtype('monetdbe_data_date', [('year', np.int16), ('month', np.uint8), ('day', np.uint8)])

time_dtype = _struct_dtype('monetdbe_data_time', [
    ('hours', np.uint8), ('minutes', np.uint8), ('seconds', np.uint8), ('ms', np.uint32)])

timestamp_dtype = _struct_dtype('monetdbe_data_timestamp', [
    ('date.year', np.int16), ('date.month', np.uint8), ('date.day', np.uint8),
    ('time.hours', np.uint8), ('time.minutes', np.uint8), ('time.seconds', np.uint8), ('time.ms', np.uint32)])

int128_dtype = np.dtype([('lo', np.uint64), ('hi', np.int64)] if byteorder == 'little' else
                        [('hi', np.int64), ('lo', np.uint64)])

struct_dtypes: dict[int, np.dtype] = {
    lib.monetdbe_date: date_dtype,
    lib.monetdbe_time: time_dtype,
    lib.monetdbe_timestamp: timestamp_dtype,
}

# enough digits for every decimal MonetDB supports
decimal_context = Context(prec=50)


class ColumnInfo(NamedTuple):
    name: str
    c_type: int  # how MonetDB stores the values, one of the monetdbe_types
    sql_type: str
    digits: int
    scale: int


def millisecond_step(info: Any) -> int:
    """
    The resolution of a time or timestamp type in milliseconds.
    """
    return int(10 ** max(4 - info.digits, 0))  # the number of digits is the precision + 1


def make_string(blob: Any) -> str:
    return ffi.string(blob).decode() if blob else ""


def column_info(column: Any) -> ColumnInfo:
    return ColumnInfo(
        name=make_string(column.name),
        c_type=column.type,
        sql_type=make_string(column.sql_type.name),
        digits=column.sql_type.digits,
        scale=column.sql_type.scale,
    )


def null_struct(database: Any, c_type: int) -> np.void:
    """
    The value MonetDB uses to represent a NULL for types that are stored as a struct.
    """
    dtype = struct_dtypes[c_type]
    return np.frombuffer(bytes(ffi.buffer(lib.monetdbe_null(database, c_type), dtype.itemsize)), dtype=dtype)[0]


def _days(year: np.ndarray, month: np.ndarray, day: np.ndarray) -> np.ndarray:
    months = (year.astype(np.int64) - 1970) * 12 + (month.astype(np.int64) - 1)
    days = months.astype('datetime64[M]').astype('datetime64[D]')
    return days + (day.astype(np.int64) - 1).astype('timedelta64[D]')


def _milliseconds(hours: np.ndarray, minutes: np.ndarray, seconds: np.ndarray, ms: np.ndarray) -> np.ndarray:
    total = ((hours.astype(np.int64) * 60 + minutes) * 60 + seconds) * 1000 + ms
    return total.astype('timedelta64[ms]')


def _unquote(value: str, sql_type: str) -> str:
    """
    MonetDBe returns the values of some types in the notation that is used to export them.
    """
    if len(value) < 2 or value[0] != '"' or value[-1] != '"':
        return value
    value = value[1:-1]
    if sql_type == 'json':
        value = sub(r'\\(.)', lambda m: '\n' if m.group(1) == 'n' else m.group(1), value)
    return value


class Column:
    """
    A column of a result. It refers to memory owned by the result, so don't use it after the result is cleaned up.
    All methods return copies.
    """

    def __init__(self, database: Any, column: Any, count: int, timezone_: tzinfo):
        self.info = column_info(column)
        self._count = count
        self._data = column.data
        self.timezone = timezone_
        self.null = null_struct(database, column.type) if column.type in struct_dtypes else None

    @property
    def is_text(self) -> bool:
        return bool(self.info.c_type == lib.monetdbe_str)

    @property
    def internal_size(self) -> int | None:
        """
        The number of bytes used for a value, None if this is not a fixed number.
        """
        c_type = self.info.c_type
        for dtypes in int_dtypes, float_dtypes, struct_dtypes:
            if c_type in dtypes:
                return dtypes[c_type].itemsize
        return {lib.monetdbe_bool: 1, lib.monetdbe_size_t: 8, INT128: 16}.get(c_type)

    def _view(self, dtype: np.dtype, start: int, stop: int) -> np.ndarray:
        if stop <= start:
            return np.empty(0, dtype=dtype)
        address = ffi.cast("char *", self._data) + start * dtype.itemsize
        return np.frombuffer(ffi.buffer(address, (stop - start) * dtype.itemsize), dtype=dtype)

    def _strings(self, start: int, stop: int) -> tuple[list[str], np.ndarray]:
        """
        Returns the strings and a mask. A NULL is represented by an empty string.
        """
        count = stop - start
        if count <= 0:
            return [], np.zeros(0, dtype=bool)
        pointers = ffi.cast("char **", self._data) + start
        mask = self._view(np.dtype(np.uintp), start, stop) == 0
        size = lib.mbe_joined_size(pointers, count)
        joined = ffi.new("char[]", size)
        lib.mbe_join_strings(pointers, count, joined)
        values = bytes(ffi.buffer(joined, size - 1)).decode().split('\0')
        if self.info.sql_type in ('json', 'url'):
            values = [_unquote(value, self.info.sql_type) for value in values]
        return values, mask

    def _structs(self, start: int, stop: int) -> tuple[np.ndarray, np.ndarray]:
        view = self._view(struct_dtypes[self.info.c_type], start, stop)
        mask = np.ones(len(view), dtype=bool)
        for field in view.dtype.names or ():
            mask &= view[field] == self.null[field]  # type: ignore[index]
        return view, mask

    def _datetimes(self, start: int, stop: int) -> tuple[np.ndarray, np.ndarray]:
        view, mask = self._structs(start, stop)
        if self.info.c_type == lib.monetdbe_date:
            result = _days(view['year'], view['month'], view['day'])
        else:
            result = (_days(view['date_year'], view['date_month'], view['date_day']).astype('datetime64[ms]') +
                      _milliseconds(view['time_hours'], view['time_minutes'], view['time_seconds'], view['time_ms']))
        result[mask] = np.datetime64('NaT', 'ms')
        return result, mask

    def _int128(self, start: int, stop: int) -> tuple[list[int], np.ndarray]:
        view = self._view(int128_dtype, start, stop)
        mask = (view['hi'] == np.iinfo(np.int64).min) & (view['lo'] == 0)
        return [(hi << 64) | lo for hi, lo in zip(view['hi'].tolist(), view['lo'].tolist())], mask

    def to_list(self, start: int = 0, stop: int | None = None) -> list[Any]:
        """
        Convert to Python objects, with a None for every NULL.
        """
        stop = self._count if stop is None else min(stop, self._count)
        c_type, sql_type = self.info.c_type, self.info.sql_type
        values: list[Any]

        if c_type in int_dtypes:
            view = self._view(int_dtypes[c_type], start, stop)
            mask = view == np.iinfo(view.dtype).min
            values = view.tolist()
            if sql_type == 'decimal':
                values = self._to_decimals(values)
        elif c_type in float_dtypes:
            view = self._view(float_dtypes[c_type], start, stop)
            mask = np.isnan(view)
            values = view.tolist()
        elif c_type == lib.monetdbe_str:
            values, mask = self._strings(start, stop)
        elif c_type == lib.monetdbe_bool:
            view = self._view(np.dtype(np.int8), start, stop)
            mask = view == np.iinfo(np.int8).min
            values = view.astype(bool).tolist()
        elif c_type in (lib.monetdbe_date, lib.monetdbe_timestamp):
            array, mask = self._datetimes(start, stop)
            years = array[~mask].astype('datetime64[Y]').astype(np.int64) + 1970
            if len(years) and (years.min() < 1 or years.max() > 9999):
                raise DataError(f"column '{self.info.name}' contains a date that is not supported by Python, "
                                "use fetchnumpy() instead")
            values = array.tolist()
            if sql_type == 'timestamptz':
                values = [value and value.replace(tzinfo=timezone.utc).astimezone(self.timezone) for value in values]
        elif c_type == lib.monetdbe_time:
            view, mask = self._structs(start, stop)
            values = self._to_times(view, mask)
        elif c_type == lib.monetdbe_blob:
            blobs = ffi.cast("monetdbe_data_blob *", self._data)
            return [bytes(ffi.buffer(blobs[i].data, blobs[i].size)) if blobs[i].data else None
                    for i in range(start, stop)]
        elif c_type == lib.monetdbe_size_t:
            view = self._view(np.dtype(np.uint64), start, stop)
            mask = view == 2 ** 63
            values = view.tolist()
        elif c_type == INT128:
            values, mask = self._int128(start, stop)
            if sql_type == 'decimal':
                values = self._to_decimals(values)
        else:
            raise DataError(f"column '{self.info.name}' has unsupported type {sql_type}")

        for i in np.flatnonzero(mask).tolist():
            values[i] = None  # type: ignore[call-overload]
        return values

    def _to_decimals(self, values: list[int]) -> list[Any]:
        scale = -self.info.scale
        scaleb = decimal_context.scaleb
        return [scaleb(Decimal(value), scale) for value in values]

    def _to_times(self, view: np.ndarray, mask: np.ndarray) -> list[Any]:
        fields = [view[name].tolist() for name in ('hours', 'minutes', 'seconds', 'ms')]
        values = [None if null else time(h, m, s, ms * 1000) for h, m, s, ms, null in zip(*fields, mask.tolist())]
        if self.info.sql_type == 'timetz':
            offset = self.timezone.utcoffset(None) or timedelta()
            values = [value and (datetime.combine(datetime(2000, 1, 2), value) + offset).time().replace(
                tzinfo=self.timezone) for value in values]
        return values

    def to_numpy(self, fixed_width_strings: bool = True) -> np.ndarray:
        """
        Convert to a masked NumPy array, in which every NULL is masked.
        """
        c_type, sql_type, count = self.info.c_type, self.info.sql_type, self._count
        mask: np.ndarray
        data: np.ndarray

        if c_type in int_dtypes:
            data = self._view(int_dtypes[c_type], 0, count).copy()
            mask = data == np.iinfo(data.dtype).min
            if sql_type == 'decimal':
                data = data / 10.0 ** self.info.scale
        elif c_type in float_dtypes:
            data = self._view(float_dtypes[c_type], 0, count).copy()
            mask = np.isnan(data)
        elif c_type == lib.monetdbe_str:
            strings, mask = self._strings(0, count)
            if fixed_width_strings:
                data = np.array(strings, dtype=np.str_)
            else:
                data = np.array(strings, dtype=object)
                data[mask] = None
        elif c_type == lib.monetdbe_bool:
            view = self._view(np.dtype(np.int8), 0, count)
            mask = view == np.iinfo(np.int8).min
            data = view == 1
        elif c_type in (lib.monetdbe_date, lib.monetdbe_timestamp):
            data, mask = self._datetimes(0, count)
        elif c_type == lib.monetdbe_size_t:
            view = self._view(np.dtype(np.uint64), 0, count)
            mask = view == 2 ** 63
            data = view.astype(np.int64)
        elif c_type == INT128:
            view = self._view(int128_dtype, 0, count)
            mask = (view['hi'] == np.iinfo(np.int64).min) & (view['lo'] == 0)
            data = view['lo'].astype(np.int64)
            fits = bool(np.all((view['hi'] == data >> 63) | mask))  # in 64 bits
            if sql_type == 'decimal':
                divisor = 10 ** self.info.scale
                if fits:
                    data = data / float(divisor)
                else:
                    data = np.array([value / divisor for value in self._int128(0, count)[0]], dtype=np.float64)
            elif not fits:
                data = np.empty(count, dtype=object)
                data[:] = self._int128(0, count)[0]
        else:
            if c_type == lib.monetdbe_time:
                warn(f"column '{self.info.name}' has type {sql_type}, which has no proper numpy equivalent. "
                     "Returning an array of Python objects", stacklevel=4)
            values = self.to_list()
            data = np.empty(count, dtype=object)
            data[:] = values
            mask = np.array([value is None for value in values], dtype=bool)

        return np.ma.masked_array(data, mask=mask)  # type: ignore[no-untyped-call]
