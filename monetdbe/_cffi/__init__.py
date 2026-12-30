"""
This package contains all Python code interacting with CFFI and should not be used directly from the outside world.
"""


def check_if_we_can_import_lowlevel() -> None:
    try:
        from monetdbe._lowlevel import ffi, lib  # noqa: F401
    except ImportError as e:
        raise ImportError(
            f"{e}\n"
            "The MonetDB shared libraries can't be loaded. We recommend you use the MonetDBe-Python binary wheels. "
            "If you compiled MonetDBe-Python yourself, make sure libmonetdbe and the libraries it depends on can be "
            "found, for example by setting LD_LIBRARY_PATH (Linux), DYLD_LIBRARY_PATH (macOS) or PATH (Windows)."
        ) from e
