=====================
Developer information
=====================


Setting up a testing environment
================================

First build MonetDB, see :doc:`installation` for what you need for that::

    $ python engine/build.py

Then install MonetDBe-Python in development mode in a virtual environment::

    $ python3 -m venv venv
    $ source venv/bin/activate
    $ pip install -e ".[test,lint,doc]"

Changes to the Python code are used directly. Run the last command again after changing ``embed.h`` or
``native_utilities.c``.


Tests and checks
================

These are also run on every pull request::

    $ pytest
    $ ruff check .
    $ mypy
    $ sphinx-build -W doc doc/_build


How it works
============

* ``monetdbe/_cffi/builder.py`` compiles the bindings to the C API of MonetDBe, which is declared in ``embed.h``.
* ``monetdbe/_cffi/engine.py`` starts and stops MonetDB. There can be only one per process. MonetDB should be stopped by
  the thread that started it, so this is done in a background thread.
* ``monetdbe/_cffi/internal.py`` is a thin layer on top of the C API. The conversions to and from Python and numpy are in
  ``convert.py``, ``bind.py`` and ``append.py``.
* The other modules implement the DB-API.


The MonetDB version
===================

The version of MonetDB is set in ``engine/build.py``. The changes we need are in ``engine/patches``, each with an
explanation. They should be removed once they are part of MonetDB.


Making a release
================

Update ``monetdbe/version.py`` and ``CHANGELOG.md`` and push a tag with the version number. The *Wheels* workflow builds
and tests the wheels for all platforms with cibuildwheel, and uploads them to PyPI. This requires a `trusted publisher
<https://docs.pypi.org/trusted-publishers/>`_ for the ``wheels.yml`` workflow and the ``pypi`` environment.
