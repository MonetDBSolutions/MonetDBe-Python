from re import DOTALL, compile
from typing import Any

from monetdbe import exceptions
from monetdbe._lowlevel import ffi

# for example: ParseException:SQLparser:42000!syntax error
error_matcher = compile(r"^[^:!]*:[^!]*?:?(?P<code>[0-9A-Z]{5})!(?P<msg>.*)$", flags=DOTALL)

# MonetDB SQLSTATE codes
errors: dict[str, type[exceptions.Error]] = {
    '2D000': exceptions.IntegrityError,  # COMMIT: failed
    '40000': exceptions.IntegrityError,  # DROP TABLE: FOREIGN KEY constraint violated
    '40002': exceptions.IntegrityError,  # INSERT INTO: UNIQUE constraint violated
    'M0M29': exceptions.IntegrityError,  # The code monetdb emitted before Jun2020
    '45000': exceptions.OperationalError,  # 'Result set construction failed'
    '07001': exceptions.ProgrammingError,  # Parameter .* not bound to a value
}

# used if the exact code is not listed above
error_classes: dict[str, type[exceptions.Error]] = {
    '22': exceptions.DataError,  # for example a value that is out of range or can't be converted
    '23': exceptions.IntegrityError,
    '25': exceptions.OperationalError,  # START TRANSACTION: cannot start a transaction within a transaction
    '42': exceptions.OperationalError,  # syntax error, no such table, identifier unknown
}


def to_exception(message: str) -> exceptions.Error:
    """
    Translate a MonetDB error message to the matching Python exception.
    """
    message = message.strip()
    match = error_matcher.match(message)
    if not match:
        return exceptions.DatabaseError(message)
    code, msg = match.group('code'), match.group('msg')
    return errors.get(code, error_classes.get(code[:2], exceptions.DatabaseError))(msg)


def check_error(raw: Any) -> None:
    """
    Raises:
         exceptions.Error: or subclass in case of error, which exception depends on the error type.
    """
    if raw:
        raise to_exception(ffi.string(raw).decode(errors='replace'))
