from pprint import pprint
from typing import Any


def get_info() -> dict[str, Any]:
    """
    Fetch some MonetDBe specific properties
    """
    from monetdbe import __version__, connect
    from monetdbe._cffi.internal import version

    with connect() as con:
        environment = dict(con.execute("select name, value from env()").fetchall())

    return {"monetdbe_python": __version__, "monetdbe": version(), "environment": environment}


def print_info() -> None:
    pprint(get_info())
