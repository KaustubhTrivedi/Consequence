import pytest

from consequence.engine import Engine


@pytest.fixture
def offers_gone_stale(monkeypatch):
    """The dry run (`Engine.dry_run`) finds nothing wrong with any Proposal, as if the world only changed after it was
    offered. The dry run is advice made when a Character proposes something, so an Action the engine would refuse
    is normally never offered. This is how a test reaches the engine's own refusal of a Proposal that was offered
    while still allowed: the Turn validates again and stays authoritative."""
    monkeypatch.setattr(Engine, "dry_run", lambda self, *args, **kwargs: [])
