"""
MonetDB is picky about threads, using it the wrong way should result in an exception and not in a crash.
"""
import gc
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Thread

import pytest

import monetdbe


def run(function, *args):
    with ThreadPoolExecutor(1) as executor:
        return executor.submit(function, *args).result()


def test_use_from_other_thread():
    with monetdbe.connect() as con:
        cursor = con.execute("select 1")
        for function in (con.cursor, con.commit, con.rollback, con.close, cursor.fetchone, cursor.fetchnumpy,
                         lambda: con.execute("select 1"), lambda: cursor.execute("select 1")):
            with pytest.raises(monetdbe.ProgrammingError):
                run(function)
        assert cursor.fetchall() == [(1,)]


def test_check_same_thread():
    with pytest.raises(monetdbe.NotSupportedError):
        monetdbe.connect(check_same_thread=False)


def test_connection_per_thread(tmp_path):
    """issue 10 and 123"""
    count = 8
    barrier = Barrier(count)

    def insert(number):
        with monetdbe.connect(tmp_path, autocommit=True) as con:
            barrier.wait()
            for i in range(20):
                assert con.execute("select ?", (number,)).fetchone() == (number,)
            return len(con.execute("select * from test").fetchall())

    with monetdbe.connect(tmp_path) as con:
        con.execute("create table test (i int)")
        con.executemany("insert into test values (?)", [(1,), (2,)])
        con.commit()
        with ThreadPoolExecutor(count) as executor:
            assert list(executor.map(insert, range(count))) == [2] * count


def test_first_connection_in_a_thread_that_ends():
    def create():
        with monetdbe.connect() as con:
            return con.execute("select 1").fetchall()

    for _ in range(5):
        assert run(create) == [(1,)]
    assert create() == [(1,)]


def test_connections_overlap_between_threads():
    con1 = monetdbe.connect(autocommit=True)
    con1.execute("create table test (i int)")

    def work():
        con2 = monetdbe.connect(autocommit=True)
        con2.execute("insert into test values (1)")
        con2.close()

    run(work)
    assert con1.execute("select * from test").fetchall() == [(1,)]
    con1.close()
    # everything is closed, so the database is gone
    with monetdbe.connect() as con:
        assert con.execute("select * from tables where name = 'test'").fetchall() == []


def test_thread_that_does_not_close():
    connections = []

    def work():
        con = monetdbe.connect()
        con.execute("create table test (i int)")
        connections.append((con, con.execute("select 1")))

    thread = Thread(target=work)
    thread.start()
    thread.join()
    con, cursor = connections.pop()
    with pytest.raises(monetdbe.ProgrammingError):
        cursor.fetchall()
    del con, cursor
    with monetdbe.connect() as con:
        assert con.execute("select * from tables where name = 'test'").fetchall() == []


def test_garbage_collection_in_other_thread():
    objects = [monetdbe.connect()]
    objects.append(objects[0].execute("select 1"))
    objects.append(objects)  # a cycle

    def collect():
        objects.clear()
        gc.collect()

    run(collect)
    with monetdbe.connect() as con:
        assert con.execute("select 2").fetchall() == [(2,)]


def test_multiple_connections_in_a_thread(tmp_path):
    con1 = monetdbe.connect(tmp_path)
    con2 = monetdbe.connect(tmp_path)
    con1.execute("create table test (i int)")
    assert con2.execute("select * from tables where name = 'test'").fetchall() == []
    con1.commit()
    con2.rollback()
    assert con2.execute("select * from test").fetchall() == []
    con1.close()
    assert con2.execute("select * from test").fetchall() == []
    con2.close()


def test_other_database_while_open(tmp_path):
    """issue 5"""
    with monetdbe.connect(tmp_path / 'a'):
        with pytest.raises(monetdbe.OperationalError, match="only one active database"):
            monetdbe.connect(tmp_path / 'b')
        with pytest.raises(monetdbe.OperationalError, match="only one active database"):
            monetdbe.connect()
    monetdbe.connect(tmp_path / 'b').close()


def run_script(script):
    result = subprocess.run([sys.executable, '-W', 'ignore', '-X', 'faulthandler', '-c', script], capture_output=True, text=True,
                            timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ''
    return result.stdout


def test_exit_without_close(tmp_path):
    run_script(f"import monetdbe; con = monetdbe.connect({str(tmp_path)!r}); cursor = con.execute('select 1'); "
               "con.execute('create table test (i int)'); con.commit()")
    with monetdbe.connect(tmp_path) as con:
        assert con.execute("select * from test").fetchall() == []


def test_exit_with_connection_in_other_thread():
    run_script("""
import monetdbe, threading
event = threading.Event()
def work():
    con = monetdbe.connect()
    con.execute('select 1')
    event.set()
    threading.Event().wait()
threading.Thread(target=work, daemon=True).start()
event.wait()
""")


@pytest.mark.skipif(sys.platform == 'win32', reason="there is no fork on Windows")
def test_fork():
    script = """
import os, sys, monetdbe
def child(function):
    pid = os.fork()
    if not pid:
        try:
            os._exit(function())
        except BaseException as e:
            print(repr(e), file=sys.stderr, flush=True)
            os._exit(9)
    assert os.waitpid(pid, 0)[1] == 0

def fails(function):
    try:
        function()
    except monetdbe.Error:
        return 0
    return 1

con = monetdbe.connect()
child(lambda: fails(lambda: con.execute('select 1')))
child(lambda: fails(monetdbe.connect))
assert con.execute('select 1').fetchall() == [(1,)]
con.close()
"""
    run_script(script)


def test_repeated_open_and_close():
    for i in range(30):
        con = monetdbe.connect()
        con.execute("create table test (id int auto_increment primary key, name text)")
        con.execute("insert into test(name) values (?)", ("foo",))
        assert con.execute("select * from test").fetchall() == [(1, 'foo')]
        con.close()
