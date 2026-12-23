import re

import pytest

from cambista.db.database import MIGRATIONS_DIRECTORY

TABLE = r"(?:IF\s+(?:NOT\s+)?EXISTS\s+)?(?:ONLY\s+)?([\w\".]+)"
CREATED_TABLE = re.compile(r"\bCREATE\s+TABLE\s+(?!IF\s)([\w\".]+)", re.IGNORECASE)
LITERAL_OR_COMMENT = re.compile(r"('(?:[^']|'')*')|--[^\n]*|/\*.*?\*/", re.DOTALL)
ALTERED_TABLE = re.compile(rf"ALTER\s+TABLE\s+{TABLE}\s+(.*)", re.IGNORECASE | re.DOTALL)
UNIQUE_INDEX = re.compile(r"CREATE\s+UNIQUE\s+INDEX\b.*?\bON\s+(?:ONLY\s+)?([\w\".]+)", re.IGNORECASE | re.DOTALL)
REMOVES_OR_TIGHTENS = re.compile(r"\b(DROP|RENAME|TRUNCATE|SET\s+NOT\s+NULL|ALTER\s+(COLUMN\s+)?\S+\s+(SET\s+DATA\s+)?TYPE)\b", re.IGNORECASE)
NEXT_ACTION = re.compile(r",(?=\s*(?:ADD|ALTER|DROP|RENAME)\b)", re.IGNORECASE)
RULE = re.compile(r"\b(CONSTRAINT|CHECK|UNIQUE|PRIMARY|FOREIGN|REFERENCES|EXCLUDE)\b", re.IGNORECASE)
NOT_NULL = re.compile(r"\bNOT\s+NULL\b", re.IGNORECASE)
DEFAULT = re.compile(r"\bDEFAULT\b", re.IGNORECASE)


def without_comments(sql: str) -> str:
    return LITERAL_OR_COMMENT.sub(lambda found: found[1] or " ", sql)


def table_name(written: str) -> str:
    return written.replace('"', "").lower().removeprefix("public.")


def rejects_what_an_old_copy_writes(action: str) -> bool:
    if not action.upper().startswith("ADD"):
        return False

    return RULE.search(action) is not None or (NOT_NULL.search(action) is not None and DEFAULT.search(action) is None)


def statement_breaks(statement: str, new_tables: set[str]) -> bool:
    if index := UNIQUE_INDEX.match(statement):
        return table_name(index[1]) not in new_tables

    change = ALTERED_TABLE.match(statement)

    if change and table_name(change[1]) in new_tables:
        return False

    added = NEXT_ACTION.split(change[2]) if change else []

    return REMOVES_OR_TIGHTENS.search(statement) is not None or any(rejects_what_an_old_copy_writes(action.strip()) for action in added)


def breaks_a_running_copy(sql: str) -> bool:
    code = without_comments(sql)
    new_tables = {table_name(written) for written in CREATED_TABLE.findall(code)}

    return any(statement_breaks(statement.strip(), new_tables) for statement in code.split(";"))


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE swaps",
        "TRUNCATE swaps",
        "ALTER TABLE swaps DROP COLUMN rate",
        "ALTER TABLE swaps RENAME COLUMN rate TO price",
        "ALTER TABLE swaps ALTER COLUMN rate TYPE text",
        "ALTER TABLE swaps ALTER rate TYPE text",
        "ALTER TABLE swaps ALTER rate SET DATA TYPE text",
        "ALTER TABLE swaps ALTER COLUMN rate SET NOT NULL",
        "ALTER TABLE swaps ALTER rate SET NOT NULL",
        "ALTER TABLE swaps ADD COLUMN x text NOT NULL",
        "ALTER TABLE swaps ADD x text NOT NULL",
        "ALTER TABLE swaps ADD COLUMN a text, ADD COLUMN b numeric(20, 8) NOT NULL",
        "ALTER TABLE swaps ADD COLUMN x text UNIQUE",
        "ALTER TABLE swaps ADD CONSTRAINT rate_is_positive CHECK (rate > 0)",
        "ALTER TABLE swaps ADD CHECK (rate > 0)",
        "ALTER TABLE swaps ADD UNIQUE (rate)",
        "ALTER TABLE IF EXISTS ONLY public.swaps ADD FOREIGN KEY (rate) REFERENCES rates (id)",
        "CREATE UNIQUE INDEX one_rate ON swaps (rate)",
        "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS one_rate ON public.swaps (rate)",
        "CREATE TABLE rates (id int); CREATE UNIQUE INDEX one_rate ON swaps (rate)",
        "-- one rate for each swap\nCREATE UNIQUE INDEX one_rate ON swaps (rate)",
        "/* the rate\n   stays positive */\nALTER TABLE swaps ADD CHECK (rate > 0)",
        "CREATE TABLE rates (id int); -- and the old table\nALTER TABLE swaps ADD x text NOT NULL",
        "-- CREATE TABLE swaps came first\nCREATE UNIQUE INDEX one_rate ON swaps (rate)",
        "INSERT INTO notes VALUES ('--'); DROP TABLE swaps",
        "CREATE TABLE IF NOT EXISTS swaps (id int); ALTER TABLE swaps ADD CONSTRAINT positive CHECK (id > 0)",
        "CREATE TABLE IF NOT EXISTS swaps (id int); CREATE UNIQUE INDEX one_id ON swaps (id)",
    ],
)
def test_a_change_an_old_copy_cannot_survive_is_recognised(sql: str) -> None:
    assert breaks_a_running_copy(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "ALTER TABLE swaps ADD COLUMN x text",
        "ALTER TABLE swaps ADD COLUMN x numeric(20, 8) NOT NULL DEFAULT 0",
        "CREATE INDEX by_rate ON swaps (rate)",
        "CREATE TABLE rates (id int PRIMARY KEY, price numeric NOT NULL UNIQUE, CHECK (price > 0))",
        "CREATE TABLE rates (id int); CREATE UNIQUE INDEX one_id ON rates (id)",
        "CREATE TABLE public.rates (id int); ALTER TABLE rates ADD CONSTRAINT positive CHECK (id > 0)",
        "CREATE TABLE IF NOT EXISTS rates (id int PRIMARY KEY)",
        "-- nothing here may DROP or RENAME\nCREATE TABLE rates (id int)",
        "CREATE TABLE rates (id int); ALTER TABLE rates ADD COLUMN price numeric NOT NULL",
    ],
)
def test_a_change_an_old_copy_can_survive_is_allowed(sql: str) -> None:
    assert not breaks_a_running_copy(sql)


def test_migrations_only_make_changes_an_old_copy_can_survive() -> None:
    breaking = [path.name for path in MIGRATIONS_DIRECTORY.glob("*.sql") if breaks_a_running_copy(path.read_text(encoding="utf-8"))]

    assert breaking == []
