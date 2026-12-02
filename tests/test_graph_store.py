from concurrent.futures import ThreadPoolExecutor

import pytest
import relate

from consequence.graph_store import GraphStore


def test_committed_work_survives_reopen(tmp_path):
    path = tmp_path / "w.rl"
    store = GraphStore(path)
    store.run(lambda tx: tx.execute("CREATE (:A {id: $id})", {"id": 1}))
    store.close()

    reopened = GraphStore(path)
    rows = reopened.run(lambda tx: tx.execute("MATCH (a:A) RETURN a.id AS id"))
    reopened.close()
    assert rows == [{"id": 1}]


def test_failed_work_rolls_back_and_reraises(tmp_path):
    store = GraphStore(tmp_path / "w.rl")

    def half_done(tx):
        tx.execute("CREATE (:A {id: 1})")
        raise ValueError("precondition failed")

    with pytest.raises(ValueError, match="precondition failed"):
        store.run(half_done)

    rows = store.run(lambda tx: tx.execute("MATCH (a:A) RETURN count(a) AS c"))
    store.close()
    assert rows == [{"c": 0}]


def test_work_from_many_threads_is_serialized(tmp_path):
    store = GraphStore(tmp_path / "w.rl")

    def create(i):
        store.run(lambda tx: tx.execute("CREATE (:A {id: $id})", {"id": i}))

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(create, range(40)))

    rows = store.run(lambda tx: tx.execute("MATCH (a:A) RETURN count(DISTINCT a.id) AS c"))
    store.close()
    assert rows == [{"c": 40}]


def test_store_recovers_after_work_swallows_a_relate_error(tmp_path):
    store = GraphStore(tmp_path / "w.rl")
    store.run(lambda tx: tx.execute("CREATE CONSTRAINT a_id FOR (a:A) REQUIRE a.id IS UNIQUE"))
    store.run(lambda tx: tx.execute("CREATE (:A {id: 1})"))

    def swallow_duplicate(tx):
        try:
            tx.execute("CREATE (:A {id: 1})")
        except relate.IntegrityError:
            pass

    with pytest.raises(relate.Error):
        store.run(swallow_duplicate)

    rows = store.run(lambda tx: tx.execute("MATCH (a:A) RETURN count(a) AS c"))
    store.close()
    assert rows == [{"c": 1}]


def test_nested_run_is_refused_instead_of_deadlocking(tmp_path):
    store = GraphStore(tmp_path / "w.rl")
    with pytest.raises(RuntimeError, match="nested"):
        store.run(lambda tx: store.run(lambda inner: None))
    store.close()


def test_run_or_else_records_in_a_second_transaction_after_the_rollback(tmp_path):
    store = GraphStore(tmp_path / "or-else.rl")
    try:
        class Refused(Exception):
            pass

        def work(tx):
            tx.execute("CREATE (:Thing {name: 'attempt'})")
            raise Refused("no")

        def otherwise(tx, err):
            tx.execute("CREATE (:Thing {name: 'record'})")
            return str(err)

        assert store.run_or_else(work, Refused, otherwise) == "no"
        names = store.run(lambda tx: [r["n"] for r in tx.execute("MATCH (t:Thing) RETURN t.name AS n")])
        assert names == ["record"]
        # Anything else propagates, and nothing is written.
        with pytest.raises(ValueError):
            store.run_or_else(lambda tx: (_ for _ in ()).throw(ValueError("boom")), Refused, otherwise)
        assert store.run(lambda tx: tx.execute("MATCH (t:Thing) RETURN count(t) AS n")[0]["n"]) == 1
    finally:
        store.close()
