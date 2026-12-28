#!/usr/bin/env python3
"""
Build the version of MonetDB that MonetDBe-Python is made for.

This downloads the source code, applies our patches and installs the result in engine/install, where setup.py looks for
it. You need a C compiler, cmake, bison, git and the development files of PCRE2. Those of zlib, bzip2, xz and lz4 are
optional, they are used to read and write compressed files.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

# Mar2025 (11.53.16)
COMMIT = "46e1cc3cd8fcc9ce162f4bfeaa7f65d9ec6b4484"
URL = f"https://github.com/MonetDB/MonetDB/archive/{COMMIT}.tar.gz"

OPTIONS = {
    "CMAKE_BUILD_TYPE": "Release",
    "RELEASE_VERSION": "ON",
    "INT128": "ON",
    # All we need is the embedded library. Whatever is enabled here ends up in our wheels, with its dependencies.
    **dict.fromkeys([
        "ASSERT", "STRICT", "TESTING", "PY3INTEGRATION", "RINTEGRATION", "CINTEGRATION", "ODBC", "GEOM", "SHP", "FITS",
        "NETCDF", "WITH_CMOCKA", "WITH_CURL", "WITH_OPENSSL", "WITH_PROJ", "WITH_READLINE", "WITH_RTREE",
        "WITH_SQLPARSE", "WITH_VALGRIND", "WITH_XML2",
    ], "OFF"),
}

here = Path(__file__).resolve().parent


def run(*command: object, cwd: "Path | None" = None) -> None:
    print("+", *command, flush=True)
    subprocess.run([str(part) for part in command], check=True, cwd=cwd)


def download(work: Path) -> Path:
    source = work / f"MonetDB-{COMMIT}"
    if source.exists():
        shutil.rmtree(source)
    archive = work / f"{COMMIT}.tar.gz"
    if not archive.exists():
        print("downloading", URL, flush=True)
        partial = archive.with_suffix(".partial")
        with urllib.request.urlopen(URL) as response, open(partial, "wb") as file:
            shutil.copyfileobj(response, file)
        partial.rename(archive)
    with tarfile.open(archive) as tar:
        if hasattr(tarfile, "data_filter"):
            tar.extractall(work, filter="data")
        else:
            tar.extractall(work)
    for patch in sorted((here / "patches").glob("*.patch")):
        # make sure git doesn't see the repository we are in, since it silently skips the patch then
        subprocess.run(["git", "apply", "--verbose", str(patch)], check=True, cwd=source,
                       env={**os.environ, "GIT_CEILING_DIRECTORIES": str(work)})
    return source


def configure_arguments() -> "list[str]":
    if sys.platform == "darwin":
        bison = subprocess.run(["brew", "--prefix", "bison"], check=True, capture_output=True, text=True).stdout.strip()
        return [f"-DBISON_EXECUTABLE={bison}/bin/bison", "-DCMAKE_INSTALL_LIBDIR=lib"]
    if sys.platform == "win32":
        vcpkg = Path(os.environ.get("VCPKG_INSTALLATION_ROOT", "C:/vcpkg"))
        return ["-A", "x64", f"-DCMAKE_TOOLCHAIN_FILE={vcpkg}/scripts/buildsystems/vcpkg.cmake"]
    return ["-DCMAKE_INSTALL_LIBDIR=lib"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--prefix", type=Path, default=here / "install", help="where to install MonetDB (%(default)s)")
    parser.add_argument("--work", type=Path, default=here / "build", help="where to build MonetDB (%(default)s)")
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count(), help="number of parallel jobs (%(default)s)")
    args = parser.parse_args()

    work, prefix = args.work.resolve(), args.prefix.resolve()
    work.mkdir(parents=True, exist_ok=True)
    source = download(work)
    build = work / "cmake"
    run("cmake", "-S", source, "-B", build, f"-DCMAKE_INSTALL_PREFIX={prefix}", *configure_arguments(),
        *(f"-D{name}={value}" for name, value in OPTIONS.items()))
    run("cmake", "--build", build, "--config", "Release", "--parallel", args.jobs)
    run("cmake", "--install", build, "--config", "Release")


if __name__ == "__main__":
    main()
