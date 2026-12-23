"""Which SQL an agent may run: the checks before a person approves a change and again before it runs.

The checks read the SQL the way SQL Server does. A quote-aware T-SQL lexer splits it into code,
string literals ('...', N'...'), quoted identifiers ("..." and [...]) and comments (-- and /* */).
Comments are the only text the checks skip, so:
  - a "--" or "/*" inside a string cannot hide the rest of the statement from the checks, and
  - a forbidden word inside a string (dynamic SQL such as EXEC('DROP ...')) is still found.
SQL the lexer cannot read the same way SQL Server would is rejected, not guessed at: an
unterminated string or comment, a nested /* */ comment, a carriage return without a line feed
(SQL Server ends a -- comment there) and other control characters.

The same file is in labs/pattern1/ (the Lab 1 Action Agent), labs/pattern2/ (the Action Agent on
AgentCore Runtime) and deployment/devops-agent/lambda/query/ (the Gateway Lambda). Keep the copies
identical: tests/test_sql_guard.py fails if they differ.
"""
import re
from typing import Dict, Iterable, List, Tuple

CODE, STRING, QUOTED, BRACKET, COMMENT = "code", "string", "quoted", "bracket", "comment"

# Never allowed anywhere, not even inside a procedure body or a string
_FORBIDDEN = [
    (label, re.compile(r"(?<![A-Z0-9_@#$])" + rx + r"(?![A-Z0-9_@#$])"))
    for label, rx in [
        ("DROP", r"DROP"), ("TRUNCATE", r"TRUNCATE"), ("GRANT", r"GRANT"), ("REVOKE", r"REVOKE"),
        ("DENY", r"DENY"), ("KILL", r"KILL"), ("SHUTDOWN", r"SHUTDOWN"), ("RECONFIGURE", r"RECONFIGURE"),
        ("ALTER TABLE", r"ALTER\s+TABLE"), ("ALTER DATABASE", r"ALTER\s+DATABASE"),
        ("ALTER LOGIN", r"ALTER\s+LOGIN"), ("CREATE LOGIN", r"CREATE\s+LOGIN"),
        ("ALTER USER", r"ALTER\s+USER"), ("CREATE USER", r"CREATE\s+USER"),
        ("ALTER ROLE", r"ALTER\s+(?:SERVER\s+)?ROLE"), ("ALTER AUTHORIZATION", r"ALTER\s+AUTHORIZATION"),
        ("ALTER SERVER", r"ALTER\s+SERVER"),
        ("EXECUTE AS", r"EXEC(?:UTE)?\s+AS"),
        ("dynamic SQL", r"EXEC(?:UTE)?\s*\("), ("dynamic SQL", r"EXEC(?:UTE)?\s+@\w+(?!\s*=)"),
        ("SP_EXECUTESQL", r"SP_EXECUTESQL"), ("XP_CMDSHELL", r"XP_CMDSHELL"), ("SP_CONFIGURE", r"SP_CONFIGURE"),
        ("SP_OACREATE", r"SP_OACREATE"), ("SP_ADDROLEMEMBER", r"SP_ADDROLEMEMBER"),
        ("SP_ADDSRVROLEMEMBER", r"SP_ADDSRVROLEMEMBER"),
        ("OPENROWSET", r"OPENROWSET"), ("OPENDATASOURCE", r"OPENDATASOURCE"), ("OPENQUERY", r"OPENQUERY"),
    ]
]
# Words that start a statement. CREATE INDEX and UPDATE STATISTICS contain none after their first
# words, so one of them means a second statement, with or without a semicolon.
_STATEMENT_WORDS = re.compile(
    r"(?<![A-Z0-9_@#$])(SELECT|INSERT|UPDATE|DELETE|MERGE|ALTER|CREATE|DROP|TRUNCATE|EXEC|EXECUTE|"
    r"DECLARE|SET|BEGIN|END|COMMIT|ROLLBACK|SAVE|GRANT|REVOKE|DENY|USE|WAITFOR|WHILE|IF|ELSE|GOTO|"
    r"RETURN|BACKUP|RESTORE|DBCC|KILL|BULK|PRINT|RAISERROR|THROW|OPEN|FETCH|CLOSE|DEALLOCATE|"
    r"READTEXT|WRITETEXT|UPDATETEXT|RECONFIGURE|SHUTDOWN|CHECKPOINT)(?![A-Z0-9_@#$])")

_PROC = re.compile(r"^(?:CREATE\s+OR\s+ALTER|ALTER)\s+PROC(?:EDURE)?\s+((?:\[?\w+\]?\.)?\[?\w+\]?)", re.I)
_INDEX = re.compile(r"^CREATE\s+(?:UNIQUE\s+)?(?:NONCLUSTERED\s+)?INDEX\s+\[?\w+\]?\s+ON\s+((?:\[?\w+\]?\.)?\[?\w+\]?)", re.I)
_STATS = re.compile(r"^UPDATE\s+STATISTICS\s+((?:\[?\w+\]?\.)?\[?\w+\]?)", re.I)
_BAD_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n)")

ALL_KINDS = ("procedure", "index", "statistics")


class SqlRejected(ValueError):
    """The SQL cannot be read the same way SQL Server reads it."""


def lex(sql: str) -> List[Tuple[str, str]]:
    """Split T-SQL into (kind, text) tokens: code, string, quoted, bracket or comment."""
    if _BAD_CHARS.search(sql):
        raise SqlRejected("The SQL contains a control character or a carriage return without a line feed.")
    tokens: List[Tuple[str, str]] = []
    code: List[str] = []
    i, n = 0, len(sql)

    def flush():
        if code:
            tokens.append((CODE, "".join(code)))
            code.clear()

    while i < n:
        c, two = sql[i], sql[i:i + 2]
        if c in "'\"[":
            close = "]" if c == "[" else c
            j = i + 1
            while True:  # a doubled closing character ('' "" ]]) is part of the text
                k = sql.find(close, j)
                if k < 0:
                    raise SqlRejected("The SQL has an unterminated string or quoted name.")
                if sql[k + 1:k + 2] == close:
                    j = k + 2
                    continue
                break
            flush()
            tokens.append(({"'": STRING, '"': QUOTED, "[": BRACKET}[c], sql[i:k + 1]))
            i = k + 1
        elif two == "--":
            k = sql.find("\n", i)  # a bare \r is rejected above, so \n ends every -- comment
            k = n if k < 0 else k
            flush()
            tokens.append((COMMENT, sql[i:k]))
            i = k
        elif two == "/*":
            end = sql.find("*/", i + 2)
            if end < 0:
                raise SqlRejected("The SQL has an unterminated /* comment.")
            if sql.find("/*", i + 2, end) >= 0:
                raise SqlRejected("Nested /* */ comments are not allowed.")
            flush()
            tokens.append((COMMENT, sql[i:end + 2]))
            i = end + 2
        else:
            code.append(c)
            i += 1
    flush()
    return tokens


def _join(tokens: List[Tuple[str, str]], literals: bool) -> str:
    """The SQL without comments. literals=False also blanks strings and quoted names."""
    parts = []
    for kind, text in tokens:
        if kind == COMMENT:
            parts.append(" ")
        elif kind == CODE or literals:
            parts.append(text)
        else:
            parts.append("[x]" if kind == BRACKET else "''")
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def code_only(sql: str) -> str:
    """The SQL without comments, with strings and quoted names blanked: only what SQL Server
    runs as code. Raises SqlRejected for SQL the lexer cannot read the way SQL Server does."""
    return _join(lex(sql or ""), literals=False)


def check(sql: str, allowed: Iterable[str] = ALL_KINDS) -> Dict[str, object]:
    """{'ok': True, 'kind', 'target'} for allowed SQL, else {'ok': False, 'error'}.

    kind is procedure (CREATE OR ALTER PROCEDURE or ALTER PROCEDURE), index (CREATE INDEX) or statistics
    (UPDATE STATISTICS). Whether a procedure exists is for the caller to check.
    """
    allowed = tuple(allowed)
    try:
        tokens = lex(sql or "")
    except SqlRejected as e:
        return {"ok": False, "error": str(e)}
    visible = _join(tokens, literals=True)   # code and literals: what the forbidden words are checked in
    code = _join(tokens, literals=False)     # code only: where statements and semicolons are
    upper = visible.upper()
    for label, pattern in _FORBIDDEN:
        if pattern.search(upper):
            return {"ok": False, "error": f"{label} is never allowed."}

    m = _PROC.match(code)
    if m:
        if "procedure" not in allowed:
            return {"ok": False, "error": "Replacing a procedure is not allowed here."}
        # The whole batch is the procedure body: creating the procedure runs none of it.
        target = _PROC.match(visible).group(1).replace("[", "").replace("]", "")
        return {"ok": True, "kind": "procedure", "target": target}

    single = code.rstrip(";").rstrip()
    for kind, pattern in (("index", _INDEX), ("statistics", _STATS)):
        h = pattern.match(single)
        if not h or kind not in allowed:
            continue
        if ";" in single:
            return {"ok": False, "error": "Send one statement at a time."}
        second = _STATEMENT_WORDS.search(single[h.end():].upper())
        if second:
            return {"ok": False, "error": f"Send one statement at a time ({second.group(1)} starts another statement)."}
        target = pattern.match(visible).group(1)
        return {"ok": True, "kind": kind, "target": target}

    names = {"procedure": "CREATE OR ALTER PROCEDURE", "index": "CREATE INDEX", "statistics": "UPDATE STATISTICS"}
    return {"ok": False, "error": "Only " + " and ".join(names[k] for k in allowed) + " are allowed."}
