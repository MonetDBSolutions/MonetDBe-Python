"""
The metadata of this project is in pyproject.toml, this file only takes care of the extension module.

Set MONETDBE_INCLUDE_PATH and MONETDBE_LIBRARY_PATH to the include and library directory of the MonetDB to use. By
default that is the one made by engine/build.py.
"""
import os
import sys
import sysconfig
from pathlib import Path

from setuptools import setup
from setuptools.command.build_ext import build_ext as _build_ext

here = Path(__file__).resolve().parent
prefix = here / "engine" / "install"
include_dir = Path(os.environ.get("MONETDBE_INCLUDE_PATH") or prefix / "include")
library_dir = Path(os.environ.get("MONETDBE_LIBRARY_PATH") or prefix / "lib")

# one wheel works for all versions of Python, but there is no stable ABI for the free-threaded ones
options = {} if sysconfig.get_config_var("Py_GIL_DISABLED") else {"bdist_wheel": {"py_limited_api": "cp310"}}


class build_ext(_build_ext):
    def finalize_options(self) -> None:
        super().finalize_options()
        if include_dir.is_dir():
            self.include_dirs.append(str(include_dir))
        if library_dir.is_dir():
            self.library_dirs.append(str(library_dir))
            if sys.platform != "win32":
                self.rpath.append(str(library_dir))

    def run(self) -> None:
        super().run()
        # generate_series() is in a module MonetDB loads at runtime, so we need to ship it with our package
        target = here / "monetdbe" if self.inplace else Path(self.build_lib) / "monetdbe"
        for module in self.find_generator():
            self.copy_file(str(module), str(target / module.name))

    @staticmethod
    def find_generator() -> "list[Path]":
        modules = library_dir.glob("monetdb5*/*_generator.*")
        return [path for path in modules if path.suffix in (".so", ".dylib", ".dll")]

    def get_outputs(self) -> "list[str]":
        return super().get_outputs() + [os.path.join(self.build_lib, "monetdbe", m.name) for m in self.find_generator()]


setup(
    cffi_modules=["monetdbe/_cffi/builder.py:ffibuilder"],
    cmdclass={"build_ext": build_ext},
    options=options,
)
