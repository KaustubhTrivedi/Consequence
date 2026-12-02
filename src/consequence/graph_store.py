"""Single-writer access to an embedded Relate store (ADR-0002).

Relate connections are thread-affine, so the store owns one worker thread that
opens the connection and runs every unit of work on it, one at a time.
"""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from os import PathLike
from typing import Any, TypeVar

import relate

T = TypeVar("T")
U = TypeVar("U")
E = TypeVar("E", bound=BaseException)


class Transaction:
    """The handle a unit of work uses to query the store."""

    def __init__(self, conn: relate.Connection) -> None:
        self._conn = conn

    def execute(self, cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        return list(self._conn.execute(cypher, params or {}))


class GraphStore:
    """Runs units of work against one `.rl` store, each in its own transaction.

    `run` blocks the calling thread until the work finishes. Call it from
    synchronous code (such as sync FastAPI handlers, which run in a thread
    pool), not directly from an event loop.
    """

    def __init__(self, path: str | PathLike[str]) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="graph-store")
        self._worker: threading.Thread | None = None
        self._conn: relate.Connection = self._executor.submit(self._open, str(path)).result()

    def _open(self, path: str) -> relate.Connection:
        self._worker = threading.current_thread()
        conn = relate.connect(path)
        conn.autocommit = False
        return conn

    def run(self, work: Callable[[Transaction], T]) -> T:
        """Run `work` in one transaction and return its result.

        The transaction commits if `work` returns and the commit succeeds.
        Otherwise it rolls back and the error propagates.
        """
        if threading.current_thread() is self._worker:
            raise RuntimeError("nested GraphStore.run: use the Transaction you were given")
        return self._executor.submit(self._in_transaction, work).result()

    def run_or_else(
        self, work: Callable[[Transaction], T], catch: type[E], otherwise: Callable[[Transaction, E], U]
    ) -> T | U:
        """Run `work` in one transaction; if it raises `catch`, it rolls back and `otherwise(tx, error)` runs in
        a second transaction.

        Both run in one job on the writer thread, back to back, so no other unit of work can commit between
        the rollback and the second transaction.
        """
        if threading.current_thread() is self._worker:
            raise RuntimeError("nested GraphStore.run: use the Transaction you were given")

        def job() -> T | U:
            try:
                return self._in_transaction(work)
            except catch as err:
                return self._in_transaction(lambda tx, error=err: otherwise(tx, error))

        return self._executor.submit(job).result()

    def _in_transaction(self, work: Callable[[Transaction], T]) -> T:
        try:
            result = work(Transaction(self._conn))
            self._conn.commit()
        except BaseException:
            self._conn.rollback()
            raise
        return result

    def close(self) -> None:
        self._executor.submit(self._conn.close).result()
        self._executor.shutdown()
