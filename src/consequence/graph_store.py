"""Single-writer access to an embedded Relate store (ADR-0002).

Relate connections are thread-affine, so the store owns one worker thread that
opens the connection and runs every unit of work on it, one at a time.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from os import PathLike
from typing import Any, TypeVar

import relate

T = TypeVar("T")


class Tx:
    """The handle a unit of work uses to query the store."""

    def __init__(self, conn: relate.Connection) -> None:
        self._conn = conn

    def execute(self, cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        return list(self._conn.execute(cypher, params or {}))


class GraphStore:
    def __init__(self, path: str | PathLike[str]) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="graph-store")
        self._conn: relate.Connection = self._executor.submit(self._open, str(path)).result()

    @staticmethod
    def _open(path: str) -> relate.Connection:
        conn = relate.connect(path)
        conn.autocommit = False
        return conn

    def run(self, work: Callable[[Tx], T]) -> T:
        """Run `work` in one transaction on the store thread and return its result."""
        return self._executor.submit(self._in_transaction, work).result()

    def _in_transaction(self, work: Callable[[Tx], T]) -> T:
        try:
            result = work(Tx(self._conn))
        except BaseException:
            self._conn.rollback()
            raise
        self._conn.commit()
        return result

    def close(self) -> None:
        self._executor.submit(self._conn.close).result()
        self._executor.shutdown()
