"""
Everything that requires some understanding of SQL: splitting of scripts, and replacing of placeholders.
"""
from collections.abc import Callable, Iterator, Mapping, Sequence, Sized
from re import DOTALL, IGNORECASE, VERBOSE, compile
from typing import Any, NamedTuple

from monetdbe.exceptions import ProgrammingError
from monetdbe.monetize import convert

parameters_type = Sequence[Any] | Mapping[str, Any] | None

paramstyles = {"qmark", "numeric", "named", "format", "pyformat"}

# the parts of a query that are not code
_quoted = compile(r"""
      (?<![\w$])[rR]'(?:[^']|'')*'                  # raw string, a backslash has no special meaning
    | '(?:[^'\\]|\\.|'')*'                          # other strings
    | "(?:[^"]|"")*"                                # identifier
    | (?P<comment>--[^\n]*|\#[^\n]*)
    | (?P<block>/\*)                                # can be nested
    | (?P<body>\{)                                  # body of a Python, R or C function
""", DOTALL | VERBOSE)

_block_edge = compile(r"/\*|\*/")
_language = compile(r"\bLANGUAGE\s+\w+\s*$", IGNORECASE)
_word = compile(r"[^\W\d]\w*|;")

# this precedes a semicolon that is not the end of the statement
_routine = compile(r"\s*CREATE\s+(OR\s+REPLACE\s+)?((FILTER|AGGREGATE|LOADER)\s+)?(FUNCTION|PROCEDURE|TRIGGER|"
                   r"AGGREGATE|FILTER|LOADER)\b", IGNORECASE)

_placeholders: dict[str, Any] = {
    'qmark': compile(r"\?"),
    'numeric': compile(r"(?<![:\w]):(\d+)\b"),
    'named': compile(r"(?<![:\w]):([^\W\d]\w*)"),
    'format': compile(r"%s"),
    'pyformat': compile(r"%\((.*?)\)s"),
}

_values_only = compile(r"VALUES\s*\(\s*\?\s*(,\s*\?\s*)*\)\s*;?\s*$", IGNORECASE)


class Token(NamedTuple):
    kind: str  # code, quoted or comment
    text: str


def tokenize(script: str) -> Iterator[Token]:
    """
    Split a script in parts. The concatenation of the text of all tokens is the original script.
    """
    position = 0
    while position < len(script):
        match = _quoted.search(script, position)
        if not match:
            break
        start, end, kind = match.start(), match.end(), 'quoted'
        if match.group('comment'):
            kind = 'comment'
        elif match.group('block'):
            kind = 'comment'
            depth = 1
            while depth:
                edge = _block_edge.search(script, end)
                if not edge:
                    end = len(script)
                    break
                depth += 1 if edge.group() == '/*' else -1
                end = edge.end()
        elif match.group('body'):
            if _language.search(script, position, start):
                depth = 1
                while depth and end < len(script):
                    depth += {'{': 1, '}': -1}.get(script[end], 0)
                    end += 1
            else:
                kind = 'code'
        if start > position:
            yield Token('code', script[position:start])
        yield Token(kind, script[start:end])
        position = end
    if position < len(script):
        yield Token('code', script[position:])


def split_statements(script: str) -> list[str]:
    """
    Split a script in separate statements. Comments before a statement are removed, and so are empty statements.
    """
    statements: list[str] = []
    current: list[str] = []
    depth = 0  # of the compound statements in the body of a function, procedure or trigger
    previous = ''
    routine: bool | None = None

    def finish() -> None:
        nonlocal depth, previous, routine
        statement = ''.join(current).strip()
        if statement:
            statements.append(statement)
        current.clear()
        depth, previous, routine = 0, '', None

    for kind, text in tokenize(script):
        if kind != 'code':
            if kind == 'quoted' or current:
                current.append(text)
            continue
        start = 0
        for match in _word.finditer(text):
            word = match.group().upper()
            if word == ';':
                if depth <= 0:
                    current.append(text[start:match.start()])
                    start = match.end()
                    finish()
                    continue
            elif routine is None:
                routine = word == 'CREATE'
            if routine and depth == 0 and word == 'BEGIN':
                routine = bool(_routine.match(''.join(current) + text[start:]))
                depth = 1 if routine else 0
            elif routine and depth > 0:
                if word == 'END':
                    depth -= 1
                elif previous != 'END' and word in ('BEGIN', 'CASE', 'WHILE', 'IF'):
                    if word != 'IF' or not text[match.end():].lstrip().upper().startswith(('EXISTS', 'NOT EXISTS')):
                        depth += 1
            previous = word
        remaining = text[start:]
        if current or remaining.strip():
            current.append(remaining)
    # only a comment
    finish()
    return statements


def first_word(statement: str) -> str:
    """
    The upper case first word of a statement
    """
    for kind, text in tokenize(statement):
        if kind == 'code' and text.strip(' \t\r\n('):
            match = _word.search(text)
            return match.group().upper() if match else ''
        if kind == 'quoted':
            break
    return ''


def is_simple_insert(statement: str) -> bool:
    """
    True if this is an INSERT statement with only question marks as values.
    """
    code = ''.join(text if kind == 'code' else ' x ' for kind, text in tokenize(statement) if kind != 'comment')
    return bool(_values_only.search(code)) and code.count('?') == code[code.upper().rindex('VALUES'):].count('?')


def _detect_paramstyle(code: str, is_mapping: bool, paramstyle: str) -> str:
    """
    Use the style the user asks for if there are placeholders of that style, otherwise guess.
    """
    if _placeholders[paramstyle].search(code):
        return paramstyle
    for style in ('named', 'pyformat') if is_mapping else ('qmark', 'numeric', 'format'):
        if _placeholders[style].search(code):
            return style
    return paramstyle


def format_query(query: str, parameters: parameters_type = None, paramstyle: str = "qmark") -> str:
    """
    Replace the placeholders in a query with SQL literals.

    Args:
        query: a single SQL statement
        parameters: a sequence, or a mapping for the named and pyformat style
        paramstyle: the expected style of the placeholders. If there are no placeholders of this style in the query
                    the other styles are tried.
    """
    if paramstyle not in paramstyles:
        raise ValueError(f"Unknown paramstyle {paramstyle}")

    tokens = list(tokenize(query))
    code = '\n'.join(text for kind, text in tokens if kind == 'code')

    if parameters is None:
        if first_word(query) != 'PREPARE':
            for style in 'qmark', 'numeric', 'named':
                match = _placeholders[style].search(code)
                if match:
                    raise ProgrammingError(f"unexpected symbol '{match.group()[0]}' in operation, "
                                           "since there are no parameters")
        return query

    is_mapping = isinstance(parameters, Mapping)
    if isinstance(parameters, (str, bytes)) or not (
            is_mapping or (isinstance(parameters, Sized) and hasattr(parameters, '__getitem__'))):
        raise ValueError(f"parameters '{parameters}' type '{type(parameters)}' not supported")

    style = _detect_paramstyle(code, is_mapping, paramstyle)
    placeholder = _placeholders[style]
    if is_mapping and style not in ('named', 'pyformat') and placeholder.search(code):
        raise ProgrammingError("The placeholders in this query require a sequence of parameters, not a mapping")
    if not is_mapping and style in ('named', 'pyformat') and placeholder.search(code):
        raise ProgrammingError("The placeholders in this query require a mapping of parameters, not a sequence")

    replace: Callable[[Any], str]
    if is_mapping:
        def replace(match: Any) -> str:
            try:
                return convert(parameters[match.group(1)])  # type: ignore[call-overload, index]
            except KeyError as e:
                raise ProgrammingError(f"no value supplied for parameter {e}") from None
    else:
        # some sequences only support indexing
        literals = [convert(parameters[i]) for i in range(len(parameters))]  # type: ignore[index]
        if style == 'numeric':
            def replace(match: Any) -> str:
                index = int(match.group(1))
                if not 1 <= index <= len(literals):
                    raise ProgrammingError(f"no value supplied for parameter {index}")
                return literals[index - 1]
        else:
            count = len(placeholder.findall(code))
            if count != len(literals):
                raise ProgrammingError(f"Number of parameters ({len(literals)}) doesn't match the number of "
                                       f"placeholders ({count})")
            iterator = iter(literals)

            def replace(match: Any) -> str:
                return next(iterator)

    uses_percent = style in ('format', 'pyformat')
    result = []
    for kind, text in tokens:
        if kind == 'code':
            if uses_percent:
                # split first, so we don't modify the values
                parts = text.split('%%')
                text = '%'.join(placeholder.sub(replace, part) for part in parts)
            else:
                text = placeholder.sub(replace, text)
        elif uses_percent and kind == 'quoted':
            text = text.replace('%%', '%')
        result.append(text)
    return ''.join(result)
