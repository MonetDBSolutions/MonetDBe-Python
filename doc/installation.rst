============
Installation
============

Binary wheel install (recommended)
==================================

You need:

* A recent 64-bit Linux (x86-64 or ARM), macOS (15 or newer) or Windows
* Python ``>= 3.10``

Install MonetDBe-Python with::

    $ pip install monetdbe

There are two optional features. To work with Pandas DataFrames::

    $ pip install monetdbe[pandas]

To connect to MonetDB servers with the same package::

    $ pip install monetdbe[server]


Source installation
===================

If there is no wheel for your platform you need to compile MonetDB first. The source code of MonetDBe-Python contains a
script that downloads the right version, applies our patches and builds it. You need a C compiler, cmake, bison, git and
the development files of PCRE2. Those of zlib, bzip2, xz and lz4 are optional, they are used for compressed files::

    $ git clone https://github.com/MonetDBSolutions/MonetDBe-Python/
    $ cd MonetDBe-Python
    $ python engine/build.py
    $ pip install .

The result refers to the libraries in ``engine/install``, so don't remove these. Use the ``--prefix`` option to install
them somewhere else.

You can also use a MonetDB you already have, as long as it is version Mar2025 or newer. Without our patches some things
will not work, see the files in ``engine/patches``. Set the ``MONETDBE_INCLUDE_PATH`` and ``MONETDBE_LIBRARY_PATH``
environment variables to the directories where it is installed::

    $ MONETDBE_INCLUDE_PATH=<prefix>/include MONETDBE_LIBRARY_PATH=<prefix>/lib pip install .
