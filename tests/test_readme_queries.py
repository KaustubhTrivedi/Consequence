"""Every Cypher query in the README runs against the committed demo store, and its documented sample output
(row count and the rows shown) is what the store returns."""

import re
import shutil
from pathlib import Path

import pytest
import relate

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text()
# Each query, then the sample output that follows it: "Sample output (N row(s)[, first K]):" and its text block.
EXAMPLES = re.findall(
    r"```cypher\n(.*?)```\s*Sample output \((\d+) rows?(?:, first (\d+))?\):\s*```text\n(.*?)```", README, re.S
)
QUERIES = re.findall(r"```cypher\n(.*?)```", README, re.S)


def test_the_readme_has_the_conversation_queries():
    joined = "\n".join(QUERIES)
    assert "PERFORMED_BY" in joined and "AGREED_IN" in joined and ":Conversation" in joined


def test_every_readme_query_has_a_sample_output():
    assert len(EXAMPLES) == len(QUERIES)


def test_the_sample_output_uses_singular_row_for_one_row():
    assert "(1 rows" not in README


@pytest.fixture
def committed(tmp_path):
    """A connection to a copy of the committed store, so the file itself is never touched."""
    copy = tmp_path / "copy.rl"
    shutil.copy(ROOT / "data" / "hotel-crisis.rl", copy)
    conn = relate.connect(str(copy))
    yield conn
    conn.close()


def show(row):
    return " | ".join(f"{key}={value}" for key, value in dict(row).items())


@pytest.mark.parametrize(
    ("query", "count", "first", "shown"), EXAMPLES, ids=[f"query-{i}" for i in range(1, len(EXAMPLES) + 1)]
)
def test_a_readme_query_returns_its_documented_rows(committed, query, count, first, shown):
    rows = list(committed.execute(query))

    assert len(rows) == int(count)
    documented = shown.strip().splitlines()
    assert len(documented) == int(first or count)
    assert [show(r) for r in rows[: len(documented)]] == documented
