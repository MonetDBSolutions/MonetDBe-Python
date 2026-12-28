import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "int128: the test needs a MonetDB that supports 128-bit integers")


def pytest_collection_modifyitems(items):
    """
    There are no 128-bit integers on Windows, so no hugeint and at most 18 digits in a decimal.
    """
    from monetdbe._cffi.convert import INT128
    if INT128 != -1:
        return
    for item in items:
        parameters = item.callspec.params.values() if hasattr(item, 'callspec') else ()
        if item.get_closest_marker('int128') or any(isinstance(value, str) and value.startswith(('hugeint', 'decimal(38'))
                                                    for value in parameters):
            item.add_marker(pytest.mark.skip("MonetDB is built without 128-bit integers"))
