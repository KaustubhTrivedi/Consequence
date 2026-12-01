"""Characterization tests pinning relate-db 1.4.0 behaviour the engine relies on.

These test Relate, not Consequence. If an upgrade breaks one, re-check the
engine's assumptions before bumping the pin.
"""

import json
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


def test_a_json_string_property_updated_across_transactions_persists(tmp_path):
    # A Conversation's Transcript: a JSON string rewritten after each exchange, each in its own transaction.
    path = str(tmp_path / "s.rl")
    c = connect(path)
    c.execute("CREATE (:C {id: 'c1', transcript_json: '[]'})")
    c.commit()
    for n in range(3):
        [row] = list(c.execute("MATCH (x:C {id: 'c1'}) RETURN x.transcript_json AS j"))
        lines = json.loads(row["j"]) + [{"speaker": "p", "text": f"line {n} with \"quotes\" and ünïcode"}]
        c.execute("MATCH (x:C {id: 'c1'}) SET x.transcript_json = $j", {"j": json.dumps(lines)})
        c.commit()
    c.close()
    c2 = connect(path)
    [row] = list(c2.execute("MATCH (x:C {id: 'c1'}) RETURN x.transcript_json AS j"))
    assert [line["text"] for line in json.loads(row["j"])] == [
        f"line {n} with \"quotes\" and ünïcode" for n in range(3)
    ]
    c2.close()


def test_a_relationship_integer_property_reads_back_as_int_and_filters(conn):
    # HELD_IN {after_turn}: which Turn a Conversation opened after.
    conn.execute("CREATE (:T {id: 't'})")
    for n in (0, 2, 5):
        conn.execute(
            "MATCH (t:T {id: 't'}) CREATE (:C {n: $n})-[:HELD_IN {after_turn: $n}]->(t)", {"n": n}
        )
    rows = list(conn.execute(
        "MATCH (c:C)-[h:HELD_IN]->(:T {id: 't'}) WHERE h.after_turn <= $at "
        "RETURN c.n AS n, h.after_turn AS after ORDER BY n",
        {"at": 2},
    ))
    assert rows == [{"n": 0, "after": 0}, {"n": 2, "after": 2}]
    assert all(type(r["after"]) is int for r in rows)


def test_set_merges_a_map_parameter_into_a_node(conn):
    # Closing a Conversation sets status and close_reason in one SET +=.
    conn.execute("CREATE (:C {id: 'c', status: 'open', transcript_json: '[]'})")
    conn.execute("MATCH (c:C {id: 'c'}) SET c += $props", {"props": {"status": "closed", "close_reason": "hung up"}})
    assert list(conn.execute("MATCH (c:C) RETURN properties(c) AS p")) == [
        {"p": {"id": "c", "status": "closed", "close_reason": "hung up", "transcript_json": "[]"}}
    ]


def test_in_a_list_parameter_filters_on_a_property(conn):
    # A Timeline's call in progress: status IN ['ringing', 'open'].
    for i, status in enumerate(("ringing", "open", "closed")):
        conn.execute("CREATE (:C {id: $id, status: $s})", {"id": f"c{i}", "s": status})
    rows = list(conn.execute(
        "MATCH (c:C) WHERE c.status IN $going RETURN c.id AS id ORDER BY id", {"going": ["ringing", "open"]}
    ))
    assert rows == [{"id": "c0"}, {"id": "c1"}]


def test_actions_linked_to_a_node_in_a_later_transaction_are_found_by_a_list_of_ids(conn):
    # AGREED_IN: an Action links to its Conversation, and history() looks the links up for many Actions at once.
    conn.execute("CREATE (:C {id: 'c'}), (:A {id: 'a1'}), (:A {id: 'a2'}), (:A {id: 'a3'})")
    conn.commit()
    for a in ("a1", "a3"):
        rows = list(conn.execute(
            "MATCH (a:A {id: $a}), (c:C {id: 'c'}) CREATE (a)-[:AGREED_IN]->(c) RETURN 1 AS ok", {"a": a}
        ))
        assert rows == [{"ok": 1}]
    conn.commit()
    # A MATCH ... CREATE that finds nothing creates nothing and returns no rows.
    assert list(conn.execute(
        "MATCH (a:A {id: 'a2'}), (c:C {id: 'nope'}) CREATE (a)-[:AGREED_IN]->(c) RETURN 1 AS ok"
    )) == []
    rows = list(conn.execute(
        "MATCH (a:A)-[:AGREED_IN]->(c:C) WHERE a.id IN $ids RETURN a.id AS action, c.id AS c ORDER BY action",
        {"ids": ["a1", "a2", "a3", "missing"]},
    ))
    assert rows == [{"action": "a1", "c": "c"}, {"action": "a3", "c": "c"}]
