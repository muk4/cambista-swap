import re

import pytest

from cambista.db.database import MIGRATIONS_DIRECTORY

BREAKS_A_RUNNING_COPY = re.compile(r"\b(DROP|RENAME|TRUNCATE|SET\s+NOT\s+NULL|ALTER\s+COLUMN\s+\S+\s+(SET\s+DATA\s+)?TYPE)\b", re.IGNORECASE)


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE swaps",
        "ALTER TABLE swaps DROP COLUMN rate",
        "ALTER TABLE swaps RENAME COLUMN rate TO price",
        "ALTER TABLE swaps ALTER COLUMN rate TYPE text",
        "ALTER TABLE swaps ALTER COLUMN rate SET NOT NULL",
    ],
)
def test_a_change_an_old_copy_cannot_survive_is_recognised(sql: str) -> None:
    assert BREAKS_A_RUNNING_COPY.search(sql)


def test_migrations_only_make_changes_an_old_copy_can_survive() -> None:
    breaking = [path.name for path in MIGRATIONS_DIRECTORY.glob("*.sql") if BREAKS_A_RUNNING_COPY.search(path.read_text(encoding="utf-8"))]

    assert breaking == []
