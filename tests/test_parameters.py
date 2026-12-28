"""
Python values should arrive in the database unmodified, or raise an error.
"""
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

import monetdbe

plus_two = timezone(timedelta(hours=2))

# SQL type, value, expected value
round_trips = [
    ('tinyint', 127, 127),
    ('tinyint', -127, -127),
    ('smallint', 70, 70),
    ('int', 2 ** 31 - 1, 2 ** 31 - 1),
    ('bigint', 2 ** 63 - 1, 2 ** 63 - 1),
    ('bigint', -2 ** 63 + 1, -2 ** 63 + 1),
    ('hugeint', 2 ** 100, 2 ** 100),
    ('hugeint', -2 ** 100, -2 ** 100),
    ('hugeint', 0, 0),
    ('int', True, 1),
    ('double', 1, 1.0),
    ('double', -5, -5.0),
    ('double', 0.1, 0.1),
    ('double', 1.7976931348623157e308, 1.7976931348623157e308),
    ('double', 5e-324, 5e-324),
    ('double', -1e-7, -1e-7),
    ('double', float('nan'), None),
    ('double', Decimal('1.5'), 1.5),
    ('double', np.float32(0.1), 0.1),
    ('real', 0.5, 0.5),
    ('real', 3, 3.0),
    ('decimal(10,2)', Decimal('3.75'), Decimal('3.75')),
    ('decimal(10,2)', Decimal('-3.75'), Decimal('-3.75')),
    ('decimal(10,2)', Decimal('1E+3'), Decimal('1000')),
    ('decimal(10,2)', 3, Decimal('3')),
    ('decimal(10,2)', 1.25, Decimal('1.25')),
    ('decimal(18,6)', Decimal('123456789012.123456'), Decimal('123456789012.123456')),
    ('decimal(38,10)', Decimal('1234567890123456789012345678.0123456789'),
     Decimal('1234567890123456789012345678.0123456789')),
    ('bool', True, True),
    ('bool', False, False),
    ('string', 'hello', 'hello'),
    ('string', '', ''),
    ('string', "it's", "it's"),
    ('string', "a\\nb\\", "a\\nb\\"),
    ('string', 'new\nline\ttab\r', 'new\nline\ttab\r'),
    ('string', 'öéß 漢字 🎉', 'öéß 漢字 🎉'),
    ('string', '? :name %s %(name)s {0} -- /* "', '? :name %s %(name)s {0} -- /* "'),
    ('varchar(3)', 'abc', 'abc'),
    ('varchar(3)', '漢字漢', '漢字漢'),
    ('blob', b'\x00\x01\xff', b'\x00\x01\xff'),
    ('blob', b'', b''),
    ('blob', bytearray(b'abc'), b'abc'),
    ('blob', memoryview(b'abc'), b'abc'),
    ('date', date(2020, 2, 29), date(2020, 2, 29)),
    ('date', date(1, 1, 1), date(1, 1, 1)),
    ('date', '2020-02-29', date(2020, 2, 29)),
    ('time', time(1, 2, 3, 456000), time(1, 2, 3)),
    ('time(3)', time(1, 2, 3, 456000), time(1, 2, 3, 456000)),
    ('timestamp(0)', datetime(2020, 1, 2, 3, 4, 5, 678000), datetime(2020, 1, 2, 3, 4, 6)),
    ('timestamp', datetime(1960, 1, 2, 3, 4, 5, 678000), datetime(1960, 1, 2, 3, 4, 5, 678000)),
    ('timestamp', '2020-01-02 03:04:05', datetime(2020, 1, 2, 3, 4, 5)),
    ('timestamp', pd.Timestamp('2020-01-02 03:04:05'), datetime(2020, 1, 2, 3, 4, 5)),
    ('timestamp', pd.NaT, None),
    ('timestamp', np.datetime64('2020-01-02T03:04:05'), datetime(2020, 1, 2, 3, 4, 5)),
    ('timestamp', np.datetime64('NaT', 'ms'), None),
    ('timestamptz', datetime(2020, 1, 2, 3, tzinfo=plus_two), datetime(2020, 1, 2, 3, tzinfo=plus_two)),
    ('timestamptz', datetime(2020, 1, 2, 3, tzinfo=timezone.utc), datetime(2020, 1, 2, 3, tzinfo=timezone.utc)),
    ('interval second', timedelta(seconds=5, milliseconds=250), 5250),
    ('interval second', timedelta(days=-1, seconds=-5), -86405000),
    ('interval second', timedelta(milliseconds=50), 50),
    ('interval second', timedelta(milliseconds=5100), 5100),
    ('uuid', uuid.UUID('6c49869d-45dc-4b00-ae55-5bd363c0c72c'), '6c49869d-45dc-4b00-ae55-5bd363c0c72c'),
    ('uuid', '6c49869d-45dc-4b00-ae55-5bd363c0c72c', '6c49869d-45dc-4b00-ae55-5bd363c0c72c'),
    ('json', '{"a":"b\\"c"}', '{"a":"b\\"c"}'),
    ('url', 'http://www.monetdb.org/a?b=c', 'http://www.monetdb.org/a?b=c'),
    ('int', np.int64(5), 5),
    ('int', np.uint8(200), 200),
    ('int', np.ma.masked, None),
    ('int', pd.NA, None),
    ('bool', np.bool_(True), True),
    ('string', np.str_('abc'), 'abc'),
] + [(sql_type, None, None) for sql_type in (
    'tinyint', 'smallint', 'int', 'bigint', 'hugeint', 'double', 'real', 'decimal(5,2)', 'decimal(38,2)', 'bool',
    'string', 'blob', 'date', 'time', 'timestamp', 'timestamptz', 'timetz', 'interval second', 'uuid', 'json', 'url',
    'inet')]

errors = [
    ('tinyint', 128),
    ('smallint', 70000),
    ('int', 2 ** 31),
    ('bigint', 2 ** 63),
    ('decimal(4,2)', Decimal('100')),
    ('decimal(4,2)', 100),
    ('varchar(3)', 'abcd'),
    ('date', 'nonsense'),
    ('int', 'nonsense'),
    ('double', float('inf')),
    ('string', 'Hu\x00go'),  # issue 21
]


@pytest.fixture()
def con():
    with monetdbe.connect(autocommit=True) as connection:
        yield connection


@pytest.mark.parametrize('sql_type,value,expected', round_trips)
def test_round_trip(con, sql_type, value, expected):
    con.execute(f"create table test (i int, v {sql_type})")
    con.execute("insert into test values (?, ?)", (0, value))
    # the first row is a normal query, the others use a prepared statement
    con.executemany("insert into test values (?, ?)", [(1, value), (2, value), (3, value)])
    rows = con.execute("select v from test order by i").fetchall()
    assert rows == [(expected,)] * 4
    assert {type(row[0]) for row in rows} == {type(expected)}


@pytest.mark.parametrize('sql_type,value', errors)
def test_error(con, sql_type, value):
    con.execute(f"create table test (i int, v {sql_type})")
    con.execute("insert into test values (0, null)")
    with pytest.raises(monetdbe.DatabaseError):
        con.execute("insert into test values (1, ?)", (value,))
    with pytest.raises(monetdbe.DatabaseError):
        con.executemany("insert into test values (?, ?)", [(2, None), (3, None), (4, value)])
    assert con.execute("select i from test where v is not null or i in (1, 4)").fetchall() == []


def test_executemany_mixed_types(con):
    con.execute("create table test (i int, d double, s string)")
    rows = [(1, 1.5, 'a'), (2, 2, None), (None, None, 'x'), (4, np.float64(3.5), 'b'), (5, '6.5', 'c'), [6, 0.1, 'd']]
    cursor = con.executemany("insert into test values (?, ?, ?)", rows)
    assert cursor.rowcount == 6
    assert con.execute("select * from test").fetchall() == [
        (1, 1.5, 'a'), (2, 2.0, None), (None, None, 'x'), (4, 3.5, 'b'), (5, 6.5, 'c'), (6, 0.1, 'd')]


def test_executemany_wrong_number_of_parameters(con):
    con.execute("create table test (i int, j int)")
    with pytest.raises(monetdbe.ProgrammingError):
        con.executemany("insert into test values (?, ?)", [(1, 2), (1, 2), (3,)])


def test_executemany_string_that_looks_like_a_placeholder(con):
    con.execute("create table test (s string, i int)")
    con.executemany("insert into test values ('it''s 10:30?', ?)", [(1,), (2,)])
    assert con.execute("select * from test").fetchall() == [("it's 10:30?", 1), ("it's 10:30?", 2)]


def test_executemany_update(con):
    con.execute("create table test (i int, j int)")
    con.executemany("insert into test values (:i, :j)", ({'i': i, 'j': i} for i in range(5)))
    cursor = con.executemany("update test set j = ? where i > ?", [(10, 3), (20, 1)])
    assert cursor.rowcount == 1 + 3
    assert con.execute("select j from test order by i").fetchall() == [(0,), (1,), (20,), (20,), (20,)]


def test_executemany_without_parameters(con):
    con.execute("create table test (i int)")
    assert con.executemany("insert into test values (?)", []).rowcount == 0


def test_executemany_empty_string_and_unicode(con):
    con.execute("create table test (s string)")
    values = [('',), ('é' * 1000,), ('漢',), (None,)]
    con.executemany("insert into test values (?)", values)
    assert con.execute("select s from test").fetchall() == values


def test_many_rows(con):
    con.execute("create table test (i int, s string)")
    rows = [(i, str(i)) for i in range(20000)]
    con.commit()
    con.execute("begin transaction")
    con.executemany("insert into test values (?, ?)", rows)
    con.commit()
    assert con.execute("select * from test order by i").fetchall() == rows
    cursor = con.execute("select * from test order by i")
    assert [cursor.fetchone(), *cursor.fetchmany(1000), *cursor.fetchall()] == rows


def test_negative_numbers(con):
    assert con.execute("select 1-?, 1-?, 1-?", (-1, -1.0, Decimal(-1))).fetchall() == [(2, 2.0, Decimal(2))]


def test_paramstyles(con):
    for query, parameters in (
            ("select ?, ?, 'a?b:c%s%'", (1, 'x')),
            ("select :1, :2, 'a?b:c%s%'", (1, 'x')),
            ("select :first, :second, 'a?b:c%s%'", {'first': 1, 'second': 'x'}),
            ("select %s, %s, 'a?b:c%%s%%'", (1, 'x')),
            ("select %(first)s, %(second)s, 'a?b:c%%s%%'", {'first': 1, 'second': 'x'}),
    ):
        assert con.execute(query, parameters).fetchall() == [(1, 'x', 'a?b:c%s%')]


def test_modulo_and_comments(con):
    assert con.execute("select 7 % ? -- what?\n + /* :or /* what? */ */ 1", (4,)).fetchall() == [(4,)]


def test_mapping_with_the_wrong_placeholders(con):
    with pytest.raises(monetdbe.ProgrammingError):
        con.execute("select ?", {'a': 1})
    with pytest.raises(monetdbe.ProgrammingError):
        con.execute("select :a", (1,))
    with pytest.raises(ValueError):
        con.execute("select ?", "a")
