"""
The conversion of query results to NumPy and Pandas, and the other way around.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

import monetdbe

NaT = np.datetime64('NaT', 'ms')


@pytest.fixture()
def con():
    with monetdbe.connect(autocommit=True) as connection:
        yield connection


def masked(values, mask, dtype=None):
    return np.ma.masked_array(np.array(values, dtype=dtype), mask=mask)


def append(con, sql_type, array):
    con.execute(f"create table test (v {sql_type})")
    con.append('test', {'v': array})
    return [value for value, in con.execute("select v from test").fetchall()]


appends = [
    ('tinyint', np.array([1, -127, 127]), [1, -127, 127]),
    ('int', masked([1, 2, 3], [0, 1, 0]), [1, None, 3]),
    ('int', np.array([1.0, np.nan, 3.0]), [1, None, 3]),
    ('int', np.array([1.5, 2.4, -1.5]), [2, 2, -2]),
    ('int', np.array([1, None, 3], dtype=object), [1, None, 3]),
    ('int', np.array([True, False]), [1, 0]),
    ('int', np.arange(6)[::2], [0, 2, 4]),
    ('int', np.arange(3, dtype='>i4'), [0, 1, 2]),
    ('bigint', np.array([2 ** 63 - 1], dtype=np.uint64), [2 ** 63 - 1]),
    ('hugeint', np.array([1, -1, 2 ** 100, -2 ** 100, None], dtype=object), [1, -1, 2 ** 100, -2 ** 100, None]),
    ('hugeint', masked([1, -1, 5], [0, 0, 1]), [1, -1, None]),
    ('hugeint', np.array([2 ** 64 - 1], dtype=np.uint64), [2 ** 64 - 1]),
    ('double', np.array([1, 2]), [1.0, 2.0]),
    ('double', masked([1.5, 2.5], [0, 1]), [1.5, None]),
    ('double', np.array([0.5], dtype=np.float32), [0.5]),
    ('real', np.array([0.5, np.nan]), [0.5, None]),
    ('decimal(10,2)', np.array([1.25, -1.25, np.nan]), [Decimal('1.25'), Decimal('-1.25'), None]),
    ('decimal(10,2)', np.array([1.1, 2.675], dtype=np.float32), [Decimal('1.10'), Decimal('2.67')]),
    ('decimal(10,2)', np.array([5, -5]), [Decimal(5), Decimal(-5)]),
    ('decimal(10,2)', np.array([Decimal('1.25'), None]), [Decimal('1.25'), None]),
    ('decimal(18,4)', np.array([Decimal('12345678901234.5678')]), [Decimal('12345678901234.5678')]),
    ('decimal(38,2)', np.array([Decimal('-1.25'), None, 2]), [Decimal('-1.25'), None, Decimal(2)]),
    ('bool', np.array([True, False]), [True, False]),
    ('bool', masked([True, False], [0, 1]), [True, None]),
    ('string', np.array(['a', '', 'é漢🎉', "it's \\"]), ['a', '', 'é漢🎉', "it's \\"]),
    ('string', masked(['a', 'b', 'c'], [0, 1, 0]), ['a', None, 'c']),
    ('string', np.array(['a', None, np.nan, 'd'], dtype=object), ['a', None, None, 'd']),
    ('varchar(3)', np.array(['abc', '漢字漢']), ['abc', '漢字漢']),
    ('date', np.array(['2020-02-29', '1969-12-31', '0001-01-01', 'NaT'], dtype='datetime64[D]'),
     [date(2020, 2, 29), date(1969, 12, 31), date(1, 1, 1), None]),
    ('date', np.array(['1969-12-31T23:59'], dtype='datetime64[s]'), [date(1969, 12, 31)]),
    ('date', np.array([date(2020, 2, 29), None]), [date(2020, 2, 29), None]),
    ('timestamp', np.array(['2020-01-01', '1969-01-01'], dtype='datetime64[D]'),
     [datetime(2020, 1, 1), datetime(1969, 1, 1)]),
    ('timestamp', np.array(['1969-12-31T23:59:59.999999999', 'NaT'], dtype='datetime64[ns]'),
     [datetime(1969, 12, 31, 23, 59, 59, 999000), None]),
    ('timestamp', np.array(['2020-01-01T10:20:30.123'], dtype='datetime64[ms]'),
     [datetime(2020, 1, 1, 10, 20, 30, 123000)]),
    ('timestamp(0)', np.array(['2020-01-01T10:20:30.987'], dtype='datetime64[ms]'), [datetime(2020, 1, 1, 10, 20, 31)]),
    ('timestamp', np.array([datetime(2020, 1, 1, 10), None]), [datetime(2020, 1, 1, 10), None]),
    ('int', np.array([None, None]), [None, None]),
    ('string', np.array([None, None]), [None, None]),
    ('timestamp', np.array([None, None]), [None, None]),
    ('date', np.array([np.nan, np.nan]), [None, None]),
    ('int', np.array([], dtype=float), []),
]

append_errors = [
    ('tinyint', np.array([300])),
    ('tinyint', np.array([-128])),
    ('smallint', np.array([1e10])),
    ('int', np.array([np.inf])),
    ('int', np.array([2 ** 31])),
    ('bigint', np.array([2 ** 63], dtype=np.uint64)),
    ('bigint', np.array([2.0 ** 63])),
    ('hugeint', np.array([2 ** 127], dtype=object)),
    ('real', np.array([1e300])),
    ('double', np.array([np.inf])),
    ('decimal(4,2)', np.array([100.0])),
    ('decimal(4,2)', np.array([Decimal(100)])),
    ('decimal(38,2)', np.array([Decimal('Infinity')])),
    ('varchar(3)', np.array(['abcd'])),
    ('string', np.array(['a\0b'])),
    ('string', np.array(['a\0b', None], dtype=object)),
]


@pytest.mark.parametrize('sql_type,array,expected', appends)
def test_append(con, sql_type, array, expected):
    assert append(con, sql_type, array) == expected


@pytest.mark.parametrize('sql_type,array', append_errors)
def test_append_error(con, sql_type, array):
    con.execute(f"create table test (v {sql_type})")
    with pytest.raises(monetdbe.DataError):
        con.append('test', {'v': array})
    with pytest.raises(monetdbe.DatabaseError):
        con.cursor().insert('test', {'v': array})
    assert con.execute("select * from test").fetchall() == []


def test_append_different_lengths(con):
    con.execute("create table test (i int, j int)")
    with pytest.raises(monetdbe.ProgrammingError):
        con.append('test', {'i': np.arange(2), 'j': np.arange(3)})
    with pytest.raises(monetdbe.ProgrammingError):
        con.append('test', {'i': np.zeros((2, 2)), 'j': np.zeros((2, 2))})


def test_append_other_schema_and_quoted_names(con):
    con.execute('create schema "my ""schema"')
    con.execute('create table "my ""schema"."my table" ("select" int, "B c" string)')
    con.append('my table', {'B c': np.array(['x']), 'select': np.array([1])}, schema='my "schema')
    assert con.execute('select * from "my ""schema"."my table"').fetchall() == [(1, 'x')]


def test_insert_returns_cursor_with_rowcount(con):
    con.execute("create table test (i int)")
    cursor = con.cursor().insert('test', {'i': [1, 2, 3]})
    assert cursor.rowcount == 3
    assert con.total_changes == 3


def test_insert_fallback(con):
    con.execute("create table test (b blob, iv interval second, tz timestamptz, i int)")
    with pytest.warns(UserWarning, match="Falling back"):
        con.cursor().insert('test', {
            'b': [b'\x01', None],
            'iv': np.array([1500, 'NaT'], dtype='timedelta64[ms]'),
            'tz': pd.Series(pd.to_datetime(['2020-01-01 10:00+01:00', None])),
            'i': masked([1, 2], [0, 1]),
        })
    assert con.execute("select * from test").fetchall() == [
        (b'\x01', 1500, datetime(2020, 1, 1, 9, tzinfo=timezone.utc), 1), (None, None, None, None)]


fetches = [
    ('tinyint', '1', np.int8), ('smallint', '1', np.int16), ('int', '1', np.int32), ('bigint', '1', np.int64),
    ('hugeint', '1', np.int64), ('real', '1.5', np.float32), ('double', '1.5', np.float64),
    ('decimal(10,2)', '3.75', np.float64), ('decimal(38,2)', '-3.75', np.float64), ('bool', 'true', np.bool_),
    ('string', "'x'", np.dtype('<U1')), ('date', "'1969-02-03'", 'datetime64[D]'),
    ('timestamp', "'1969-02-03 01:02:03.456'", 'datetime64[ms]'),
]


@pytest.mark.parametrize('sql_type,literal,dtype', fetches)
def test_fetchnumpy(con, sql_type, literal, dtype):
    con.execute(f"create table test (i int, v {sql_type})")
    con.execute(f"insert into test values (1, {literal}), (2, null)")
    array = con.execute("select v from test order by i").fetchnumpy()['v']
    assert array.dtype == dtype
    assert array.mask.tolist() == [False, True]
    if array.dtype.kind in 'iufU':
        assert array[0] == eval(literal)
    # and back again
    con.append('test', {'i': np.array([3, 4]), 'v': array})
    assert con.execute("select count(*), count(distinct v) from test where v is not null").fetchall() == [(2, 1)]


@pytest.mark.int128
def test_large_hugeint(con):
    cursor = con.execute("select * from (values (cast(1 as hugeint) * 9223372036854775807 * 4), (null), (-1)) as t(v)")
    assert cursor.fetchnumpy()['v'].tolist() == [9223372036854775807 * 4, None, -1]
    assert cursor.fetchall() == [(9223372036854775807 * 4,), (None,), (-1,)]


@pytest.mark.int128
def test_sum_is_exact(con):
    con.execute("create table test (i bigint, d decimal(18,2))")
    con.execute("insert into test values (9223372036854775807, 0.01), (9223372036854775807, 9999999999999999.99)")
    assert con.execute("select sum(i), sum(d) from test").fetchall() == [
        (2 * 9223372036854775807, Decimal('10000000000000000.00'))]


def test_arrays_survive_the_connection():
    con = monetdbe.connect()
    con.execute("create table test (i int, f double, s string)")
    con.cursor().insert('test', {'i': np.arange(1000), 'f': np.arange(1000.0), 's': np.arange(1000).astype(str)})
    cursor = con.execute("select * from test")
    arrays, df = cursor.fetchnumpy(), cursor.fetchdf()
    con.close()
    with monetdbe.connect() as con:
        con.execute("create table test (i int)")
        con.cursor().insert('test', {'i': np.zeros(100000, dtype=int)})
    assert arrays['i'].tolist() == list(range(1000))
    assert arrays['f'].tolist() == list(range(1000))
    assert df['i'].tolist() == list(range(1000))
    assert df['s'].tolist() == [str(i) for i in range(1000)]
    arrays['i'][0] = 5  # should be writable


def test_fixed_width_strings(con):
    """issue 165"""
    con.execute("create table test (s string)")
    con.executemany("insert into test values (?)", [('a',), ('b' * 1000,), (None,)])
    cursor = con.execute("select s from test")
    assert cursor.fetchnumpy()['s'].dtype == '<U1000'
    array = cursor.fetchnumpy(fixed_width_strings=False)['s']
    assert array.dtype == object
    assert array.tolist() == ['a', 'b' * 1000, None]


def test_duplicate_column_names(con):
    cursor = con.execute("select 1 as a, 2 as a, 3 as b")
    assert {k: v.tolist() for k, v in cursor.fetchnumpy().items()} == {'a': [1], 'a_2': [2], 'b': [3]}
    df = cursor.fetchdf()
    assert list(df.columns) == ['a', 'a', 'b']
    assert df.values.tolist() == [[1, 2, 3]]


@pytest.mark.int128
def test_empty_result(con):
    con.execute("create table test (i int, s string, d date, t timestamp, x decimal(5,2), h hugeint, b blob)")
    cursor = con.execute("select * from test")
    assert all(len(array) == 0 for array in cursor.fetchnumpy().values())
    df = cursor.fetchdf()
    assert len(df) == 0
    assert len(df.columns) == 7


def test_dataframe_round_trip(con):
    df = pd.DataFrame({
        'i': np.arange(3, dtype=np.int32),
        'f': [1.5, np.nan, 2.5],
        's': ['a', None, 'c'],
        't': pd.to_datetime(['2020-01-01 10:20:30', None, '1960-01-01 00:00:00']),
        'nullable int': pd.array([1, None, 3], dtype='Int64'),
        'nullable bool': pd.array([True, None, False], dtype='boolean'),
        'nullable string': pd.array(['x', None, 'z'], dtype='string'),
        'category': pd.Categorical(['x', None, 'x']),
        'date': [date(2020, 1, 1), None, date(1960, 1, 1)],
        'decimal': [Decimal('1.5'), None, Decimal('-2.25')],
    })
    cursor = con.cursor().create('test', df)
    types = [column.type_code for column in cursor.execute("select * from test").description]
    assert types == ['int', 'double', 'varchar', 'timestamp', 'bigint', 'boolean', 'varchar', 'varchar', 'date',
                     'decimal']
    assert cursor.fetchall() == [
        (0, 1.5, 'a', datetime(2020, 1, 1, 10, 20, 30), 1, True, 'x', 'x', date(2020, 1, 1), Decimal('1.5')),
        (1, None, None, None, None, None, None, None, None, None),
        (2, 2.5, 'c', datetime(1960, 1, 1), 3, False, 'z', 'x', date(1960, 1, 1), Decimal('-2.25'))]
    result = cursor.fetchdf()
    pd.testing.assert_frame_equal(result[['i', 'f']], df[['i', 'f']])
    assert result['s'].isna().tolist() == [False, True, False]


@pytest.mark.filterwarnings("ignore:.*Falling back")
def test_create_other_types(con):
    cursor = con.cursor().create('test', {
        'b': [b'\x01\x00', b''], 'iv': [timedelta(seconds=1), None], 'u': np.array([2 ** 32 - 1, 0], dtype=np.uint32)})
    assert cursor.execute("select * from test").fetchall() == [(b'\x01\x00', 1000, 2 ** 32 - 1), (b'', None, 0)]


def test_create_frame_without_column_names(con):
    con.cursor().create('test', pd.DataFrame([[1, 2], [3, 4]]))
    assert con.execute('select "0", "1" from test').fetchall() == [(1, 2), (3, 4)]


def test_timezone(con):
    """issue 170"""
    con.execute("create table test (t timestamp with time zone)")
    value = datetime(2020, 1, 1, 10, tzinfo=timezone(timedelta(hours=5)))
    cursor = con.execute("insert into test values (?)", (value,))
    row, = cursor.execute("select t from test").fetchone()
    assert row == value
    assert row.tzinfo
    assert cursor.fetchnumpy()['t'][0] == np.datetime64('2020-01-01T05:00:00')
    assert cursor.fetchdf()['t'][0] == value


def test_dates_python_does_not_support(con):
    cursor = con.execute("select date '-5-01-01'")
    assert str(cursor.fetchnumpy()[cursor.description[0].name][0]) == '-005-01-01'
    with pytest.raises(monetdbe.DataError):
        cursor.fetchall()
