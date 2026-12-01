"""Characterization tests pinning relate-db 1.4.0 behaviour the engine relies on.

These test Relate, not Consequence. If an upgrade breaks one, re-check the
engine's assumptions before bumping the pin.
"""

import threading

import pytest
import relate


def connect(path):
    c = relate.connect(path)
    c.autocommit = False
    return c


@pytest.fixture
def conn(tmp_path):
    c = connect(str(tmp_path / "t.rl"))
    yield c
    c.close()


def count(conn, cypher="MATCH (n) RETURN count(n) AS c"):
    return list(conn.execute(cypher))[0]["c"]


def test_rollback_discards_nodes_and_relationships(conn):
    conn.execute("CREATE (:A {id: 1})")
    conn.commit()
    conn.execute("MATCH (a:A) CREATE (a)-[:R]->(:B)")
    conn.rollback()
    assert count(conn) == 1
    assert count(conn, "MATCH ()-[r]->() RETURN count(r) AS c") == 0


def test_commit_persists_across_reopen(tmp_path):
    path = str(tmp_path / "p.rl")
    c = connect(path)
    c.execute("CREATE (:A {id: 1})-[:R]->(:B {id: 2})")
    c.commit()
    c.close()
    c2 = connect(path)
    assert list(c2.execute("MATCH (:A)-[:R]->(b:B) RETURN b.id AS id")) == [{"id": 2}]
    c2.close()


def test_parameterized_queries(conn):
    conn.execute("CREATE (:A {name: $name, n: $n})", {"name": "Ana", "n": 3})
    rows = list(conn.execute("MATCH (a:A {name: $name}) RETURN a.n AS n", {"name": "Ana"}))
    assert rows == [{"n": 3}]


def test_list_of_primitives_property(conn):
    conn.execute("CREATE (:A {tags: $tags})", {"tags": ["x", "y"]})
    assert list(conn.execute("MATCH (a:A) RETURN a.tags AS t")) == [{"t": ["x", "y"]}]


def test_a_missing_property_reads_as_null_also_after_remove(conn):
    # Actions recorded before they had an actor read back with actor null.
    conn.execute("CREATE (:A {id: 1, actor: 'x'}), (:A {id: 2})")
    conn.execute("MATCH (a:A {id: 1}) REMOVE a.actor")
    rows = list(conn.execute("MATCH (a:A) RETURN a.id AS id, a.actor AS actor, properties(a) AS p ORDER BY id"))
    assert rows == [{"id": 1, "actor": None, "p": {"id": 1}}, {"id": 2, "actor": None, "p": {"id": 2}}]


def test_nested_map_property_is_rejected(conn):
    with pytest.raises(relate.DataError):
        conn.execute("CREATE (:A {m: $m})", {"m": {"k": 1}})


def test_composite_uniqueness_constraint(conn):
    conn.execute(
        "CREATE CONSTRAINT entity_key IF NOT EXISTS "
        "FOR (e:Entity) REQUIRE (e.uid, e.timeline_id) IS UNIQUE"
    )
    conn.commit()
    conn.execute("CREATE (:Entity {uid: 'g1', timeline_id: 't1'})")
    conn.execute("CREATE (:Entity {uid: 'g1', timeline_id: 't2'})")
    conn.commit()
    with pytest.raises(relate.IntegrityError):
        conn.execute("CREATE (:Entity {uid: 'g1', timeline_id: 't1'})")


def test_composite_index(conn):
    conn.execute("CREATE INDEX entity_lookup IF NOT EXISTS FOR (e:Entity) ON (e.uid, e.timeline_id)")
    conn.commit()
    conn.execute("CREATE (:Entity {uid: 'g1', timeline_id: 't1', name: 'Ana'})")
    rows = list(
        conn.execute(
            "MATCH (e:Entity {uid: $uid, timeline_id: $t}) RETURN e.name AS name",
            {"uid": "g1", "t": "t1"},
        )
    )
    assert rows == [{"name": "Ana"}]


def test_connection_is_bound_to_opening_thread(conn):
    errors = []

    def use():
        try:
            conn.execute("RETURN 1 AS x")
        except relate.ProgrammingError as e:
            errors.append(e)

    t = threading.Thread(target=use)
    t.start()
    t.join()
    assert errors, "expected Relate to refuse use from another thread"
