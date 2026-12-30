"""
Conversion of Python values to SQL literals.
"""
import datetime
import decimal
import uuid
from collections.abc import Callable
from typing import Any

import numpy as np

from monetdbe.converters import PrepareProtocol, adapters
from monetdbe.exceptions import DataError, InterfaceError


def monet_none(data: None) -> str:
    """
    returns a NULL string
    """
    return "NULL"


def monet_bool(data: bool) -> str:
    """
    returns "true" or "false"
    """
    return "true" if data else "false"


def monet_escape(data: Any) -> str:
    """
    returns an escaped string
    """
    data = str(data)
    if '\0' in data:
        raise DataError("MonetDB doesn't support null characters in a string")
    if '\\' in data:
        # the E makes sure backslashes are interpreted, independent of the settings of the database
        return "E'" + data.replace("\\", "\\\\").replace("'", "''") + "'"
    return "'" + data.replace("'", "''") + "'"


def monet_identifier_escape(data: Any) -> str:
    """
    returns an escaped identifier
    """
    return '"' + str(data).replace('"', '""') + '"'


def monet_bytes(data: Any) -> str:
    """
    converts bytes to a blob
    """
    return f"blob '{bytes(data).hex()}'"


def monet_int(data: Any) -> str:
    # the parentheses prevent that 1-? becomes the start of a comment
    return str(int(data)) if data >= 0 else f"({int(data)})"


def monet_float(data: Any) -> str:
    data = float(data)
    if data != data:  # yes this is how you can check if a float is a NaN
        return 'NULL'
    if data in (float('inf'), float('-inf')):
        raise DataError("MonetDB doesn't support infinity")
    text = repr(data)
    if 'e' not in text:
        text += 'e0'  # otherwise it is a decimal
    return f"({text})" if text[0] == '-' else text


def monet_float32(data: Any) -> str:
    return monet_float(str(data))  # the shortest notation that results in the same value


def monet_decimal(data: decimal.Decimal) -> str:
    if data.is_nan():
        return 'NULL'
    if data.is_infinite():
        raise DataError("MonetDB doesn't support infinity")
    text = format(data, 'f')
    return f"({text})" if text[0] == '-' else text


def monet_date(data: datetime.date) -> str:
    return f"date '{data.isoformat()}'"


def monet_time(data: datetime.time) -> str:
    if data != data:  # pandas.NaT
        return 'NULL'
    if data.utcoffset() is not None:
        return f"time(6) with time zone '{data.isoformat()}'"
    return f"time(6) '{data.replace(tzinfo=None).isoformat()}'"


def monet_datetime(data: datetime.datetime) -> str:
    if data != data:  # pandas.NaT
        return 'NULL'
    text = datetime.datetime.isoformat(data, sep=' ', timespec='microseconds')
    if data.utcoffset() is not None:
        return f"timestamp with time zone '{text}'"
    return f"timestamp '{text[:26]}'"


def monet_timedelta(data: datetime.timedelta) -> str:
    if data != data:  # pandas.NaT
        return 'NULL'
    milliseconds = data // datetime.timedelta(milliseconds=1)
    sign = '-' if milliseconds < 0 else ''
    seconds, milliseconds = divmod(abs(milliseconds), 1000)
    # MonetDB doesn't accept a fraction that is zero
    fraction = f".{milliseconds:03d}" if milliseconds else ""
    return f"interval '{sign}{seconds}{fraction}' second"


def monet_datetime64(data: np.datetime64) -> str:
    if np.isnat(data):
        return 'NULL'
    if np.datetime_data(data.dtype)[0] in 'YMWD':
        return f"date '{data.astype('datetime64[D]')}'"
    text = str(data.astype('datetime64[us]')).replace('T', ' ')
    return f"timestamp '{text}'"


def monet_timedelta64(data: np.timedelta64) -> str:
    if np.isnat(data):
        return 'NULL'
    return monet_timedelta(data.astype('timedelta64[us]').item())


def monet_uuid(data: uuid.UUID) -> str:
    return f"uuid '{data}'"


# the order matters: the first match is used for subclasses
mapping: list[tuple[type, Callable[[Any], str]]] = [
    (str, monet_escape),
    (bool, monet_bool),
    (int, monet_int),
    (float, monet_float),
    (bytes, monet_bytes),
    (bytearray, monet_bytes),
    (memoryview, monet_bytes),
    (decimal.Decimal, monet_decimal),
    (datetime.datetime, monet_datetime),
    (datetime.time, monet_time),
    (datetime.date, monet_date),
    (datetime.timedelta, monet_timedelta),
    (type(None), monet_none),
    (uuid.UUID, monet_uuid),
    (np.bool_, monet_bool),
    (np.timedelta64, monet_timedelta64),  # this is a subclass of np.integer
    (np.integer, monet_int),
    (np.float32, monet_float32),
    (np.floating, monet_float),
    (np.datetime64, monet_datetime64),
    (np.ma.core.MaskedConstant, monet_none),
]

mapping_dict: dict[type, Callable[[Any], str]] = dict(mapping)


def adapt(data: Any) -> Any:
    """
    Apply the adapter the user registered for this type, or the __conform__ method of the object.
    """
    type_ = type(data)
    if adapters:
        adapter = adapters.get((type_, PrepareProtocol))
        if adapter:
            return adapter(data)
    if type_ in mapping_dict:
        return data
    if hasattr(data, '__conform__'):
        try:
            adapted = data.__conform__(PrepareProtocol)
        except Exception as e:
            raise InterfaceError(f"Error in the __conform__ method of {type_}: {e!r}") from e
        if adapted is not None:
            return adapted
    return data


def convert(data: Any) -> str:
    """
    Convert a value to a SQL literal.
    """
    data = adapt(data)
    type_ = type(data)
    function = mapping_dict.get(type_)
    if function:
        return function(data)
    for base, function in mapping:
        if issubclass(type_, base):
            return function(data)
    if type_.__name__ in ('NAType', 'NaTType'):  # pandas
        return 'NULL'
    raise InterfaceError(f"type {type_} not supported as value")
