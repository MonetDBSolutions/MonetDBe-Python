"""
This is a build-time utility that will generate the monetdbe._lowlevel CFFI bridging shared library.
"""
from pathlib import Path

from cffi import FFI

here = Path(__file__).resolve().parent

# the ffibuilder object needs to exist and be configured in the module namespace so setup.py can reach it
ffibuilder = FFI()
ffibuilder.set_source("monetdbe._lowlevel", source=(here / "native_utilities.c").read_text(), libraries=["monetdbe"])
ffibuilder.cdef((here / "embed.h").read_text())

if __name__ == "__main__":
    ffibuilder.compile(verbose=True)
