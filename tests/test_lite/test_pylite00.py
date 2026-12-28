from unittest import TestCase, skip

import numpy
import numpy as np
import pandas as pd
import pytest

import monetdbe


class TestmonetdbeBase(TestCase):

    def test_regular_selection(self):
        with monetdbe.connect() as con:
            con.execute('CREATE TABLE pylite00 (i INTEGER)')
            con.execute('INSERT INTO pylite00 VALUES (1), (2), (3), (4), (5)')
            result = con.execute('SELECT * FROM pylite00').fetchdf()
            assert len(result['i']) == 5, "Incorrect result"

    def test_monetdbe_create(self):
        with monetdbe.connect() as conn:
            cur = conn.cursor().create('pylite01', {'i': numpy.arange(1000)})
            result = cur.execute('select * from pylite01').fetchdf()
            assert len(result['i']) == 1000, "Incorrect result"

    def test_monetdbe_insert(self):
        with monetdbe.connect() as conn:
            cur = conn.cursor().create('pylite02', {'i': numpy.arange(1000)})
            cur.insert('pylite02', {'i': numpy.arange(1000)})
            result = cur.execute('select * from pylite02').fetchdf()
            assert len(result['i']) == 2000, "Incorrect result"

    def test_monetdbe_create_multiple_columns(self):
        arrays = numpy.arange(100000).reshape((5, 20000))
        with monetdbe.connect() as con:
            cur = con.cursor().create('pylite03',
                                      {'i': arrays[0], 'j': arrays[1], 'k': arrays[2], 'l': arrays[3],
                                       'm': arrays[4]})
            result = cur.execute('select * from pylite03').fetchnumpy()
            assert len(result) == 5, "Incorrect amount of columns"
            assert len(result['i']) == 20000, "Incorrect amount of rows"

    def test_sql_types(self):
        with monetdbe.connect() as con:
            cur = con.execute('CREATE TABLE pylite04_decimal(d DECIMAL(18,3))')
            """
            cur.insert('pylite04_decimal', {'d': numpy.arange(100000).astype(numpy.int64)})
            result = cur.execute('SELECT * FROM pylite04_decimal').fetchdf()
            assert result['d'][0] == 0, "Incorrect result"
            """

            cur.execute('CREATE TABLE pylite04_date(d DATE)')
            cur.execute("INSERT INTO pylite04_date VALUES ('2000-01-01')")
            result = cur.execute('SELECT d FROM pylite04_date').fetchdf()
            assert result['d'][0] == pd.Timestamp('2000-01-01'), "Incorrect result"

    def test_connections(self):
        # create two clients
        conn = monetdbe.connect(autocommit=True)
        conn2 = monetdbe.connect()
        # create a table within a transaction in one client
        cur = conn.cursor()
        cur.create('pylite05', {'i': numpy.arange(1000)})

        # check that table was successfully created
        result = conn.execute('SELECT MIN(i) AS minimum FROM pylite05').fetchnumpy()
        assert result['minimum'][0] == 0, "Incorrect result"
        # the table is also visible for the other client
        result = conn2.execute('SELECT MIN(i) AS minimum FROM pylite05').fetchnumpy()
        assert result['minimum'][0] == 0, "Incorrect result"
        # but changes are not, until these are committed
        conn2.rollback()
        conn.execute('BEGIN TRANSACTION')
        conn.execute('INSERT INTO pylite05 VALUES (-1)')
        assert conn2.execute('SELECT MIN(i) FROM pylite05').fetchone() == (0,)
        conn2.rollback()
        conn.commit()
        assert conn2.execute('SELECT MIN(i) FROM pylite05').fetchone() == (-1,)
        conn.close()
        conn2.close()

    def test_non_existent_table(self, ):
        # select from non-existent table
        with monetdbe.connect() as con:
            with pytest.raises(monetdbe.DatabaseError):
                con.execute('select * from nonexistenttable')

    def test_invalid_connection_object(self):
        # invalid connection object
        with monetdbe.connect() as con:
            with pytest.raises(TypeError):
                con.execute('select * from tables', client=33)

    def test_invalid_colnames(self):
        # invalid colnames
        with monetdbe.connect() as con:
            with pytest.raises(monetdbe.DatabaseError):
                con.cursor().create('pylite06', {33: []})

    def test_empty_colnames(self):
        # empty colnames
        with monetdbe.connect() as con:
            with pytest.raises(monetdbe.DatabaseError):
                con.cursor().create('pylite07', {'': []})

    def test_invalid_key_dict(self):
        # dictionary with invalid keys
        d = dict()
        d[33] = 44
        with monetdbe.connect() as con:
            with pytest.raises(monetdbe.ProgrammingError):
                con.cursor().create('pylite08', d)

    def test_missing_dict_key(self):
        # missing dict key in insert
        with monetdbe.connect() as conn:
            cur = conn.cursor().create('pylite09', dict(a=[], b=[], c=[]))
            with pytest.raises(monetdbe.DatabaseError):
                cur.insert('pylite09', dict(a=33, b=44))

    def test_bad_column_number(self):
        # too few columns in insert
        with monetdbe.connect() as conn:
            cur = conn.cursor().create('pylite10', dict(a=[], b=[], c=[]))
            with pytest.raises(monetdbe.DatabaseError):
                cur.insert('pylite10', {'a': [33], 'b': [44]})

    def test_many_sql_statements(self):
        for i in range(5):  # FIXME 1000
            with monetdbe.connect() as conn:
                cur = conn.execute('CREATE TABLE pylite11 (i INTEGER)')
                cur.insert('pylite11', {'i': numpy.arange(10).astype(numpy.int32)})
                result = cur.execute('SELECT * FROM pylite11').fetchdf()
                assert result['i'][0] == 0, "Invalid result"
                conn.execute('DROP TABLE pylite11')
                conn.execute('ROLLBACK')

    def test_null_string_insertion_bug(self):
        with monetdbe.connect() as con:
            cur = con.execute("CREATE TABLE pylite12 (s varchar(2))")
            cur.insert('pylite12', {'s': np.array(['a', None])})
            result = cur.execute("SELECT * FROM pylite12").fetchnumpy()
            expected = numpy.ma.masked_array(['a', 'a'], mask=[0, 1])
            numpy.testing.assert_array_equal(result['s'], expected)
