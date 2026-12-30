# MonetDB/e-Python

MonetDB/e-Python - the serverless Python embedded MonetDB

![alt text](MonetPython.svg)

Want to store and search a massive amount of numbers? You don't want to run a database service? Is SQLite too slow for what you want to do? Search no further! MonetDBe-Python is here. Just pip install the binary wheel on your Windows, Linux or OS X system and you are ready to go, no compilation needed.

MonetDBe-Python internally relies on a serverless and trimmed-down version of the blazingly fast MonetDB, the open-source column-store database.

The documentation can be found at: https://monetdbe.readthedocs.io/
[![Documentation Status](https://readthedocs.org/projects/monetdbe/badge/?version=latest)](http://monetdbe.readthedocs.io/?badge=latest)

The source code can be found at: https://github.com/monetdBSolutions/MonetDBe-Python/


# install

You need:

 * A recent 64-bit Linux, macOS or Windows
 * Python `>= 3.10`

Install MonetDBe-Python with:
```
$ pip install monetdbe
```

Some features need another package. Use `pip install monetdbe[pandas]` if you want to work with Pandas DataFrames, and
`pip install monetdbe[server]` to also connect to MonetDB servers.


# usage

Just import and get started, no running a server required. Connecting without
an argument starts an in-memory storage instance:
```
>>> from monetdbe import connect
>>> con = connect()
>>> con.execute('select name, type, system from tables order by id limit 5').fetchdf()
        name  type  system
0    schemas    10    True
1      types    10    True
2  functions    10    True
3       args    10    True
4  sequences    10    True
```

Give the name of a directory to store the data on disk:
```
>>> con = connect('path/to/database')
>>> con.execute('create table test (id int, name varchar(10))')
>>> con.executemany('insert into test values (?, ?)', [(1, 'one'), (2, 'two')])
>>> con.commit()
```

Read [the documentation](https://monetdbe.readthedocs.io/) for more, and the [changelog](CHANGELOG.md) before you upgrade
from an older version.

See another simple example illustrating the Pandas support in this notebook:

https://github.com/MonetDBSolutions/MonetDBe-Python/blob/master/notebooks/basic_example.ipynb


