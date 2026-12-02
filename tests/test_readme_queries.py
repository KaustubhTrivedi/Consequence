"""Every Cypher query in the README runs against the committed demo store and returns rows."""

import re
import shutil
from pathlib import Path

import pytest
import relate

ROOT = Path(__file__).parent.parent
QUERIES = re.findall(r"```cypher\n(.*?)```", (ROOT / "README.md").read_text(), re.S)


def test_the_readme_has_the_conversation_queries():
    joined = "\n".join(QUERIES)
    assert "PERFORMED_BY" in joined and "AGREED_IN" in joined and ":Conversation" in joined


@pytest.mark.parametrize("query", QUERIES, ids=[f"query-{i}" for i in range(1, len(QUERIES) + 1)])
def test_a_readme_query_runs_against_the_committed_store(tmp_path, query):
    copy = tmp_path / "copy.rl"
    shutil.copy(ROOT / "data" / "hotel-crisis.rl", copy)
    conn = relate.connect(str(copy))
    try:
        assert list(conn.execute(query))
    finally:
        conn.close()
