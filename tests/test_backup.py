"""
issue 6 and 98
"""
import tarfile
from datetime import date

import numpy as np
import pytest

import monetdbe

SCRIPT = r"""
create schema "other schema";
create table test (i int primary key, s string, d date, b blob, x decimal(10,2), f double, j json);
create table "other schema"."quoted ""table" ("quoted ""column" string);
create view v as select i, s from test where s <> ';';
create function twice(i int) returns int begin declare j int; set j = i * 2; return j; end;
"""

ROWS = [
    (1, 'it\'s "quoted"; \\ with a\nnew line\tand a tab', date(2020, 1, 1), b'\x00\x01', None, 0.1, '{"a":"b\\"c"}'),
    (2, None, None, None, None, None, None),
    (3, '', date(1, 1, 1), b'', 3, -1e-300, '[1,2]'),
    (4, 'NULL 漢字', None, None, None, None, None),
]


def fill(con):
    con.executescript(SCRIPT)
    con.executemany("insert into test values (?, ?, ?, ?, ?, ?, ?)", ROWS)
    con.execute('insert into "other schema"."quoted ""table" values (?)', ("x;\n;",))
    con.commit()


def verify(con):
    assert con.execute("select * from test order by i").fetchall() == ROWS
    assert con.execute('select * from "other schema"."quoted ""table"').fetchall() == [("x;\n;",)]
    assert con.execute("select i, twice(i) from v order by i").fetchall() == [(1, 2), (3, 6), (4, 8)]


@pytest.mark.parametrize('on_disk', [False, True])
def test_backup_and_restore(tmp_path, on_disk):
    path = tmp_path / 'backup.sql'
    with monetdbe.connect(tmp_path / 'original' if on_disk else None) as con:
        fill(con)
        con.backup(path)
        assert not con.in_transaction
        verify(con)
    with monetdbe.connect(tmp_path / 'restored' if on_disk else None) as con:
        con.restore(path)
        assert not con.in_transaction
        verify(con)


def test_iterdump():
    with monetdbe.connect() as con:
        fill(con)
        statements = list(con.iterdump())
    assert any(statement.startswith('CREATE TABLE "sys"."test"') for statement in statements)
    assert any(statement.startswith('INSERT INTO "sys"."test"') for statement in statements)


@pytest.mark.int128
def test_all_types(tmp_path):
    columns = {
        'boolean': 'true', 'tinyint': '-127', 'bigint': '9223372036854775807', 'real': '0.1', 'double': '1e-300',
        'hugeint': "cast('-170141183460469231731687303715884105727' as hugeint)", 'decimal(38,5)': '-0.00001',
        'date': "'-5-01-02'", 'time(6)': "'01:02:03.123456'", 'time(6) with time zone': "'01:02:03.123456+03:00'",
        'timestamp': "'2020-01-02 01:02:03.123456'",
        'timestamp with time zone': "'2020-01-02 01:02:03.123456+03:00'",
        'interval second': "interval '-1.05' second", 'interval day': "interval '3' day",
        'interval month': "interval '-14' month", 'inet': "'127.0.0.1/24'", 'url': "'http://a/b?c=d'",
        'uuid': "'6c49869d-45dc-4b00-ae55-5bd363c0c72c'", 'json': "'{}'", 'blob': "blob '0102'",
    }
    names = [f"c{i}" for i in range(len(columns))]
    query = f"select {', '.join(f'cast({name} as string)' for name in names)} from test"
    with monetdbe.connect() as con:
        con.execute(f"create table test ({', '.join(' '.join(item) for item in zip(names, columns))})")
        con.execute(f"insert into test values ({', '.join(columns.values())})")
        con.execute(f"insert into test values ({', '.join(['null'] * len(columns))})")
        con.commit()
        expected = con.execute(query).fetchall()
        con.rollback()
        con.backup(tmp_path / 'backup.sql')
    with monetdbe.connect() as con:
        con.restore(tmp_path / 'backup.sql')
        assert con.execute(query).fetchall() == expected


def test_all_objects(tmp_path):
    with monetdbe.connect(autocommit=True) as con:
        con.executescript("""
            create sequence sq start with 5;
            create table parent (id int auto_increment primary key, s string unique);
            create table child (p int references parent(id) on delete cascade, n int default next value for sq);
            insert into parent(s) values ('a'), ('b');
            insert into child(p) values (2);
            comment on table child is 'it''s; a comment';
            create index ix on child(n);
            create merge table merged (a int);
            create table part (a int);
            insert into part values (7);
            alter table merged add table part;
            create trigger tr after insert on parent referencing new row as n for each row
                begin atomic insert into part values (n.id); insert into part values (n.id); end;
        """)
        con.backup(tmp_path / 'backup.sql')
    with monetdbe.connect(autocommit=True) as con:
        con.restore(tmp_path / 'backup.sql')
        con.execute("insert into parent(s) values ('c')")
        con.execute("insert into child(p) values (3)")
        assert con.execute("select * from child order by p").fetchall() == [(2, 5), (3, 6)]
        assert con.execute("select a from merged order by a").fetchall() == [(3,), (3,), (7,)]
        assert con.execute("select remark from sys.comments where remark like 'it%'").fetchall() == [("it's; a comment",)]
        with pytest.raises(monetdbe.IntegrityError):
            con.execute("insert into child(p) values (4)")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_restore_mclient_dump(tmp_path, newline):
    path = tmp_path / 'backup.sql'
    path.write_text(r"""START TRANSACTION;
CREATE TABLE "sys"."test" (
	"i" INTEGER,
	"s" CHARACTER LARGE OBJECT
);
COPY 3 RECORDS INTO "sys"."test" FROM stdin USING DELIMITERS E'\t',E'\n','"';
1	"a;\n\"b"
2	NULL
3	";"
COMMIT;
""", newline=newline)
    with monetdbe.connect() as con:
        con.restore(path)
        assert con.execute("select * from test").fetchall() == [(1, 'a;\n"b'), (2, None), (3, ';')]


def test_snapshot(tmp_path):
    path = tmp_path / 'backup.tar.gz'
    with monetdbe.connect(tmp_path / 'original') as con:
        fill(con)
        con.backup(path)
        verify(con)
    with tarfile.open(path) as archive:
        name = archive.getnames()[0].split('/')[0]
        archive.extractall(tmp_path / 'restored', **({'filter': 'data'} if hasattr(tarfile, 'data_filter') else {}))
    with monetdbe.connect(tmp_path / 'restored' / name) as con:
        verify(con)


def test_snapshot_in_memory(tmp_path):
    with monetdbe.connect() as con:
        with pytest.raises(monetdbe.NotSupportedError):
            con.backup(tmp_path / 'backup.tar')


def test_backup_errors(tmp_path):
    with monetdbe.connect() as con:
        with pytest.raises(TypeError):
            con.backup(None)
        with pytest.raises(FileExistsError):
            con.backup(tmp_path)
        con.execute("create table test (i int)")
        with pytest.raises(monetdbe.OperationalError):
            con.backup(tmp_path / 'backup.sql')
        with pytest.raises(monetdbe.OperationalError):
            con.restore(tmp_path / 'backup.sql')
    with pytest.raises(monetdbe.ProgrammingError):
        con.backup(tmp_path / 'backup.sql')


def test_failed_restore(tmp_path):
    path = tmp_path / 'backup.sql'
    path.write_text('create table test (i int);\nnonsense;\n')
    with monetdbe.connect(autocommit=True) as con:
        with pytest.raises(monetdbe.DatabaseError):
            con.restore(path)
        assert con.execute("select count(*) from tables where name = 'test'").fetchall() == [(0,)]


def test_large_backup(tmp_path):
    values = np.arange(100000)
    with monetdbe.connect() as con:
        con.cursor().create('test', {'i': values, 's': values.astype(str)})
        con.commit()
        con.backup(tmp_path / 'backup.sql')
    with monetdbe.connect() as con:
        con.restore(tmp_path / 'backup.sql')
        result = con.execute("select * from test order by i").fetchnumpy()
        assert (result['i'] == values).all()
        assert (result['s'] == values.astype(str)).all()
