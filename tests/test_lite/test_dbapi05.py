import monetdbe

class TestDescription(object):
    def test_description(self, monetdbe_cursor):
        monetdbe_cursor.execute('select * from sys.tables')
        assert monetdbe_cursor.description is not None

    def test_description_fields(self, monetdbe_cursor):
        monetdbe_cursor.execute('select name from sys.tables')
        assert monetdbe_cursor.description[0][0] == "name"
        assert monetdbe_cursor.description[0][1] == "varchar"
        assert monetdbe_cursor.description[0][1] == monetdbe.STRING
        assert monetdbe_cursor.description[0][1] != monetdbe.NUMBER
