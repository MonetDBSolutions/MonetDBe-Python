import logging
import subprocess
import sys
from datetime import date
from time import sleep

import pytest

import monetdbe


def test_two_cursors():
    with monetdbe.connect() as con:
        con.execute("create table test (i int)")
        cur1 = con.execute("select 1 union all select 2")
        cur2 = con.execute("select 3 union all select 4")
        assert cur1.fetchone() == (1,)
        assert cur2.fetchall() == [(3,), (4,)]
        con.execute("insert into test values (1)")
        cur2.close()
        assert cur1.fetchall() == [(2,)]


def test_cursor_after_commit():
    with monetdbe.connect() as con:
        con.execute("create table test (i int)")
        con.executemany("insert into test values (?)", [(i,) for i in range(3)])
        rows = []
        for i, in con.execute("select i from test order by i"):
            con.execute("insert into test values (?)", (i + 10,))
            con.commit()
            rows.append(i)
        assert rows == [0, 1, 2]


def test_cursor_after_rollback():
    with monetdbe.connect() as con:
        cursor = con.execute("select 1")
        con.rollback()
        with pytest.raises(monetdbe.InterfaceError):
            cursor.fetchall()
        assert cursor.execute("select 2").fetchall() == [(2,)]


def test_context_manager(tmp_path):
    with monetdbe.connect(tmp_path) as con:
        con.execute("create table test (i int)")
    with pytest.raises(monetdbe.ProgrammingError):
        con.execute("select 1")
    with pytest.raises(ZeroDivisionError):
        with monetdbe.connect(tmp_path) as con:
            con.execute("insert into test values (1)")
            1 / 0
    with pytest.warns(UserWarning, match="rolled back"):
        with monetdbe.connect(tmp_path) as con:
            con.execute("insert into test values (1)")
            with pytest.raises(monetdbe.OperationalError):
                con.execute("nonsense")
    with monetdbe.connect(tmp_path) as con:
        assert con.execute("select * from test").fetchall() == []


def test_autocommit():
    with monetdbe.connect(autocommit=True) as con:
        con.execute("create table test (i int)")
        con.commit()  # should not fail, there is just nothing to do
        con.rollback()
        assert not con.in_transaction
        con.cursor().transaction().execute("insert into test values (1)")
        assert con.in_transaction
        con.rollback()
        assert con.execute("select * from test").fetchall() == []


def test_rowcount_and_total_changes():
    with monetdbe.connect() as con:
        cursor = con.cursor()
        assert cursor.execute("create table test (i int)").rowcount == -1
        assert cursor.execute("insert into test values (1), (2)").rowcount == 2
        assert cursor.execute("select * from test").rowcount == 2
        assert cursor.execute("delete from test where i = 1").rowcount == 1
        assert con.total_changes == 3


def test_lastrowid():
    with monetdbe.connect() as con:
        cursor = con.execute("create table test (id int auto_increment, i int)")
        assert cursor.lastrowid is None
        assert cursor.execute("insert into test (i) values (5)").lastrowid == 1
        assert cursor.execute("insert into test (i) values (5), (6)").lastrowid == 3


@pytest.mark.int128
def test_description():
    """issue 113 and 119"""
    with monetdbe.connect() as con:
        cursor = con.execute("create table test (d decimal(10,2), s varchar(20), f double, t timestamp, h hugeint, "
                             "b blob, i int)")
        assert cursor.description is None
        description = cursor.execute("select * from test").description
        assert [(c.name, c.type_code, c.internal_size, c.precision, c.scale) for c in description] == [
            ('d', 'decimal', 8, 10, 2), ('s', 'varchar', None, 20, None), ('f', 'double', 8, 53, None),
            ('t', 'timestamp', 12, 7, None), ('h', 'hugeint', 16, 127, None), ('b', 'blob', None, None, None),
            ('i', 'int', 4, 31, None)]
        assert [c.type_code == monetdbe.NUMBER for c in description] == [True, False, True, False, True, False, True]
        assert description[1].type_code == monetdbe.STRING
        assert description[3].type_code == monetdbe.DATETIME
        assert description[5].type_code == monetdbe.BINARY


def test_multiple_statements():
    """issue 121"""
    with monetdbe.connect() as con:
        assert con.execute("select ';', 1 -- ;\n; /* ; */").fetchall() == [(';', 1)]
        assert con.execute("select ? ;", (';select 2',)).fetchall() == [(';select 2',)]
        with pytest.raises(monetdbe.ProgrammingError):
            con.execute("select 1; select 2")
        for query in '', ' ', ';', '-- nothing', '/* nothing */ ;;':
            with pytest.raises(monetdbe.OperationalError):
                con.execute(query)


def test_colon_in_string():
    """issue 127"""
    with monetdbe.connect() as con:
        assert con.execute("select 'a:b', time '10:20:30'").fetchall()[0][0] == 'a:b'
        assert con.execute("select 'a:b ?', ?", (1,)).fetchall() == [('a:b ?', 1)]


def test_non_ascii_column_name():
    """issue 99"""
    with monetdbe.connect() as con:
        cursor = con.execute('select 1 as "\xff漢"')
        assert cursor.description[0].name == '\xff漢'
        assert list(cursor.fetchnumpy()) == ['\xff漢']


def test_executescript():
    with monetdbe.connect() as con:
        cursor = con.executescript("""
            -- a comment; with a semicolon
            create table test (s string);
            insert into test values ('a;b'), ('it''s'), (E'\\';');
            create function f(i int) returns int
            begin
                declare j int;
                set j = case when i > 5 then 1 else 0 end;
                if j = 1 then return 10; else set j = 3; end if;
                while j < 5 do set j = j + 1; end while;
                return j;
            end;
            select f(6), f(5);
        """)
        assert cursor.fetchall() == [(10, 5)]
        assert con.execute("select * from test").fetchall() == [('a;b',), ("it's",), ("';",)]


def test_generate_series():
    """issue 162"""
    with monetdbe.connect() as con:
        assert con.execute("select * from generate_series(1, 5)").fetchall() == [(1,), (2,), (3,), (4,)]
        assert con.execute("select count(*) from generate_series(timestamp '2020-01-01', timestamp '2020-01-02', "
                           "interval '1' hour)").fetchall() == [(24,)]


def test_querylog():
    """issue 173, this crashes without our patch for MonetDB"""
    with monetdbe.connect(autocommit=True) as con:
        con.execute("call sys.querylog_enable()")
        con.execute("select 42")
        con.execute("call sys.querylog_disable()")
        rows = con.execute("select owner, query from sys.querylog_catalog").fetchall()
        assert ('monetdb', 'select 42\n;') in rows
        assert len(con.execute("select * from sys.querylog_calls").fetchall()) > 0


def test_system_tables():
    """issue 174 and 141, all types used in the system tables should be supported"""
    with monetdbe.connect(autocommit=True) as con:
        names = con.execute("select s.name, t.name from sys.tables t, sys.schemas s where t.schema_id = s.id "
                            "and t.system order by 1, 2").fetchall()
        assert len(names) > 100
        for schema, name in names:
            try:
                cursor = con.execute(f'select * from "{schema}"."{name}"')
            except monetdbe.DatabaseError as e:
                logging.info("%s.%s: %s", schema, name, e)
                continue
            rows = cursor.fetchall()
            with_numpy = cursor.fetchnumpy()
            assert all(len(array) == len(rows) for array in with_numpy.values())


def test_query_timeout():
    with monetdbe.connect(querytimeout=1) as con:
        assert con.execute("select 1").fetchall() == [(1,)]
        with pytest.raises(monetdbe.DatabaseError, match="[Tt]imeout"):
            con.execute("select count(*) from sys.columns a, sys.columns b, sys.columns c, sys.columns d "
                        "where a.name || b.name < c.name || d.name")


def test_session_timeout():
    con = monetdbe.connect(timeout=1)
    assert con.execute("select 1").fetchall() == [(1,)]
    sleep(1.1)
    with pytest.raises(monetdbe.OperationalError, match="timeout"):
        con.execute("select 1")
    con.close()
    monetdbe.connect().close()


def test_uri(tmp_path):
    """issue 22"""
    path = tmp_path / 'my db'
    with pytest.raises(monetdbe.OperationalError):
        monetdbe.connect(f"{path.as_uri()}?mode=rw", uri=True)
    with monetdbe.connect(f"{path.as_uri()}?mode=rwc&autocommit=true&nr_threads=2&memorylimit=500", uri=True) as con:
        con.execute("create table test (i int)")
        assert not con.in_transaction
    assert path.exists()
    with monetdbe.connect(path) as con:
        assert con.execute("select * from test").fetchall() == []
    for uri in "file::memory:", "file:whatever?mode=memory", "file:":
        with monetdbe.connect(uri, uri=True) as con:
            assert con.execute("select * from tables where name = 'test'").fetchall() == []
    for uri in "http://localhost/", "file:a?mode=what", "file:a?nonsense=1", "file:a?nr_threads=x", "file://host/a":
        with pytest.raises(monetdbe.OperationalError):
            monetdbe.connect(uri, uri=True)


def test_not_supported():
    with pytest.raises(monetdbe.NotSupportedError):
        monetdbe.connect(username='monetdb', password='monetdb')
    with monetdbe.connect() as con:
        for name in 'set_authorizer', 'create_collation', 'create_aggregate', 'set_progress_handler', 'create_function':
            with pytest.raises(monetdbe.NotSupportedError):
                getattr(con, name)(None)
        with pytest.raises(monetdbe.NotSupportedError):
            con.cursor().scroll(1)


def test_trace_callback():
    """issue 31"""
    with monetdbe.connect() as con:
        queries = []
        con.set_trace_callback(queries.append)
        con.execute("create table test (i int)")
        con.executemany("insert into test values (?)", [(1,), (2,)])
        con.set_trace_callback(None)
        con.execute("select 1")
        assert queries == ["create table test (i int)", "insert into test values (1)", "insert into test values (2)"]


def test_load_extension():
    with monetdbe.connect() as con:
        with pytest.raises(monetdbe.OperationalError, match="enable_load_extension"):
            con.load_extension("nonsense")
        con.enable_load_extension(True)
        with pytest.raises(monetdbe.OperationalError, match="Failed to load the extension"):
            con.load_extension("nonsense")


def test_row():
    with monetdbe.connect() as con:
        con.row_factory = monetdbe.Row
        rows = con.execute("select 1 as a, 'x' as b union all select 1, 'x' union all select 2, 'x' order by a").fetchall()
        assert rows[0] == rows[1] != rows[2]
        assert hash(rows[0]) == hash(rows[1]) != hash(rows[2])
        assert dict(rows[0]) == {'a': 1, 'b': 'x'}
        assert repr(rows[0]) == "<Row {'a': 1, 'b': 'x'}>"

        class MyCursor(monetdbe.Cursor):
            pass

        assert con.cursor(MyCursor).execute("select 5 as c").fetchone()['c'] == 5


def test_python_functions_are_not_available():
    with monetdbe.connect() as con:
        with pytest.raises(monetdbe.DatabaseError):
            con.executescript("create function f(i int) returns int language python { return i; }; select f(1)")


def test_connect_to_server():
    """issue 65 and 78"""
    pytest.importorskip("pymonetdb")
    with monetdbe.connect(autocommit=True, host="localhost", port=0) as con:
        con.execute("create table test (i int, d date)")
        con.execute("insert into test values (1, '2020-01-01')")
        remote = monetdbe.connect(f"monetdb://localhost:{con.get_port()}/in-memory?user=monetdb&password=monetdb")
        cursor = remote.cursor()
        cursor.execute("select * from test")
        assert cursor.fetchall() == [(1, date(2020, 1, 1))]
        remote.close()


def test_get_port():
    with monetdbe.connect() as con:
        assert con.get_port() is None


def test_import_does_not_need_pandas():
    """issue 169"""
    script = """
import sys
sys.modules['pandas'] = None
import monetdbe
with monetdbe.connect() as con:
    con.cursor().create('test', {'a': [1, 2]})
    cursor = con.execute('select * from test')
    assert cursor.fetchnumpy()['a'].tolist() == [1, 2]
    try:
        cursor.fetchdf()
    except ImportError as e:
        assert 'monetdbe[pandas]' in str(e)
    else:
        assert False
"""
    subprocess.run([sys.executable, '-c', script], check=True, timeout=30)


def test_info():
    from monetdbe._cffi.util import get_info
    assert 'gdk_dbname' in get_info()['environment']


def test_error_in_open_does_not_leak(tmp_path):
    file = tmp_path / 'file'
    file.write_text('')
    for _ in range(3):
        with pytest.raises(monetdbe.OperationalError):
            monetdbe.connect(file / 'sub')
    monetdbe.connect().close()


def test_query_log_after_restart():
    for i in range(4):
        with monetdbe.connect(autocommit=True) as con:
            assert con.execute("select * from sys.querylog_catalog").fetchall() == []
            assert con.execute("select * from sys.querylog_calls").fetchall() == []
            con.execute("call sys.querylog_enable()")
            con.execute("select 42").fetchall()
            assert any('42' in query for query, in con.execute("select query from sys.querylog_catalog").fetchall())
