=====
Usage
=====

MonetDBe-Python follows the `Python DB-API <https://peps.python.org/pep-0249/>`_, and where possible the ``sqlite3``
module of Python. This page is about the things that are special.


Connections and threads
=======================

``connect()`` opens an in-memory database, ``connect('path/to/directory')`` one that is stored on disk::

    import monetdbe

    with monetdbe.connect('my_database') as con:
        con.execute("create table test (id int, name varchar(10))")
        con.execute("insert into test values (?, ?)", (1, 'one'))

At the end of the ``with`` block the transaction is committed and the connection is closed. If there was an exception all
changes are rolled back.

* A process can have one active database. You can open as many connections to it as you like. Close them all before you
  open another database.
* All connections to the in-memory database share the same data. It is gone when the last one is closed.
* A connection, with its cursors, can only be used by the thread that opened it. Open a connection in every thread that
  needs one.
* Only one process can use a database at a time. To share it, see `Access for other programs`_.
* Don't fork while a connection is open. Use the ``spawn`` method of ``multiprocessing``.


Transactions
============

A transaction is started automatically, and ends when you call ``commit()`` or ``rollback()``. Use
``connect(autocommit=True)`` if you don't want this.

MonetDB uses optimistic concurrency control. If two connections change the same table at the same time, one of them gets an
exception when it does the commit, and should try again. After an error in a query you have to call ``rollback()`` before you
can continue.


Parameters
==========

Question marks are replaced by the values of a sequence, names by those of a dictionary::

    con.execute("select * from test where id = ?", (1,))
    con.execute("select * from test where id = :id", {'id': 1})

``executemany()`` executes a statement for every item. This is convenient, but to add a lot of data it is much faster to
insert columns.


Numpy and Pandas
================

A result can be fetched as a dictionary of numpy (masked) arrays, or as a Pandas DataFrame::

    con.execute("select * from test").fetchnumpy()
    con.execute("select * from test").fetchdf()

These are also the fastest way to get your data into MonetDB. ``create()`` makes a table for you, ``insert()`` adds rows to
a table that exists::

    cursor = con.cursor()
    cursor.create('measurement', {'time': np.arange(1000), 'value': np.random.random(1000)})
    cursor.insert('measurement', df)


Strings with backslashes
========================

MonetDB interprets backslashes in SQL strings, so ``'C:\new'`` contains a newline. This is not a problem for parameters.
If you write the string in the query put an R in front of it, for example for the path of a file on Windows::

    con.execute(r"copy into test from R'C:\new\test.csv'")


Backups
=======

``backup()`` writes the committed data of an open database to a file. ``restore()`` reads it into an empty one::

    con.backup('backup.sql')

    with monetdbe.connect('new_database') as new:
        new.restore('backup.sql')

The file is a SQL script, it can also be used by the ``mclient`` program of MonetDB. For a database on disk you can also make
an archive of the files, which is faster. Unpack it to use it::

    con.backup('backup.tar.gz')


Access for other programs
=========================

Other programs, for example those that use JDBC or ODBC, can connect to your database while it is open in Python. Choose an
address and port to listen on::

    con = monetdbe.connect('my_database', host='localhost', port=50000)

The user name and password are ``monetdb``. The name of the database is that of its directory, or ``in-memory``. So the URL
for JDBC is ``jdbc:monetdb://localhost:50000/my_database``. **Anyone who can connect to the port and knows the password has
full access**. Change the password before you use an address others can reach::

    con.execute("alter user set password 'secret' using old password 'monetdb'")

If you use 0 as port a free one is picked, ``con.get_port()`` returns it.

The other way around, use a URL to connect to a MonetDB server. You get a connection of `pymonetdb
<https://pymonetdb.readthedocs.io/>`_ then, which you should install with ``pip install monetdbe[server]``::

    con = monetdbe.connect('monetdb://localhost:50000/demo?user=monetdb&password=monetdb')
