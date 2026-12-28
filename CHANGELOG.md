# Changelog

## 0.12.0 (unreleased)

A new low-level layer, support for all current versions of Python and fixes for most of the open issues.

### Upgrading

 * A database made by an older version is upgraded when you open it, after that the older version can't open it any more.
   Make a copy of the directory first.
 * Python 3.10 or newer is required.
 * Pandas is optional now (#169). Install it with `pip install monetdbe[pandas]` if you use `fetchdf()`.
 * `type_code` in the description of a cursor is the SQL type, for example `'varchar'` or `'decimal'` (#113, #119).
   Compare it with `monetdbe.STRING`, `NUMBER`, `DATETIME`, `BINARY` or `ROWID`.
 * `with connect() as con` commits the transaction at the end, or does a rollback after an exception, and closes the
   connection.
 * Only one database can be active in a process. Opening a second one raises a clear exception (#5).
 * A connection can only be used by the thread that opened it, all others get a `ProgrammingError`.
 * `execute()` accepts a single statement, use `executescript()` for more. Queries that are not a string raise a
   `TypeError`.
 * EXPLAIN and PLAN raise a `NotSupportedError`, since MonetDB has no way to return their result to us (#118).
 * Timestamps with a time zone are returned as datetimes with a time zone (#170).
 * Removed modules that were not meant for others: `monetdbe.types`, `monetdbe.compat`, `monetdbe.pythonize` and the old
   `monetdbe._cffi` modules (#116).

### New

 * Wheels for Linux (x86-64 and ARM), macOS and Windows that work with Python 3.10 and all newer versions, and wheels for
   free-threaded Python (#143, #179). They contain MonetDB Mar2025.
 * Use as many connections to a database as you like, from multiple threads (#10, #123).
 * Every cursor has its own result. Executing a query doesn't affect other cursors of the connection any more.
 * `Connection.backup()`, `restore()` and `iterdump()` (#6, #98).
 * `connect()` supports `uri=True` (#22), and connects to a server if you give it a `monetdb://` URL (#78).
 * Use the `host`, `port` and `usock` arguments of `connect()` to give other clients, like JDBC and ODBC, access to an
   embedded database (#65).
 * `detect_types`, adapters and converters work like those of sqlite3 (#56, #57).
 * `set_trace_callback()`, `load_extension()` and `executescript()` (#31).
 * The `generate_series()` SQL function (#162).
 * `fetchnumpy(fixed_width_strings=False)` returns strings as Python objects (#165).

### Fixed

 * Parameters are no longer converted silently to another value. An int for a double column stored garbage for example (#54,
   #117).
 * NULL values of all types are recognised (#168).
 * 128-bit integers, large decimals, and all types used in the system tables (#141, #174).
 * Colons, question marks and semicolons in strings, comments and quoted names (#121, #127).
 * Names of columns and paths with non-ASCII characters on Windows (#84, #99).
 * Strings with a zero byte, which MonetDB doesn't support, raise a `DataError` instead of being cut off (#21).
 * Crashes in the query log (#173) and when a database is closed while it is still busy.
 * Upgrading a database made by an older version doesn't print the upgrade code, and doesn't fail (#108).
