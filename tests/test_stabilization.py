"""Regression tests for the first stabilization batch."""
import asyncio
import pytest
from core.memory.controller import MemoryController
from core.memory.episodic import EpisodicMemoryController
from core.memory.semantic import SemanticMemoryController
from core.orchestration.fork import MnemosForkManager


def test_perceive_persists_once(tmp_path, monkeypatch):
    import core.memory.episodic as episodic
    monkeypatch.setattr(episodic, "encoder", None)
    mem = MemoryController(base_artifacts_dir=tmp_path)
    asyncio.run(mem.perceive("same message", "user"))
    asyncio.run(mem.perceive("same message", "user"))
    records = mem.episodic._load_jsonl()
    assert len(records) == len(mem.episodic.memories) == 2
    assert records[0].id != records[1].id
    assert len(EpisodicMemoryController(mem.episodic.storage_path).memories) == 2


def test_semantic_retirement_survives_reload(tmp_path):
    path = tmp_path / "semantic.jsonl"
    mem = SemanticMemoryController(path)
    mem.add_fact("I like coffee", "preference")
    original = mem.lookup("I like coffee")
    assert original.id == mem.fact_id("I like coffee")
    mem.add_fact("I like coffee", "preference")
    assert len(mem._load_jsonl()) == 1
    replacement_id = mem.fact_id("I dislike coffee")
    assert mem.retire_fact(original.id, replacement_id)
    mem.add_fact("I dislike coffee", "preference", supersedes_id=original.id)
    restored = SemanticMemoryController(path)
    assert restored.lookup("I like coffee") is None
    assert restored.lookup("I like coffee", include_obsolete=True).metadata["superseded_by"] == replacement_id
    assert restored.lookup("I dislike coffee").supersedes_id == original.id


@pytest.mark.parametrize("identifier", ["../escape", "/tmp/escape", "..", "nested/name"])
def test_fork_rejects_path_escape(tmp_path, identifier):
    manager = MnemosForkManager(tmp_path)
    with pytest.raises(ValueError):
        manager.get_fork_path(identifier)
    with pytest.raises(ValueError):
        manager.create_fork(identifier)
    with pytest.raises(ValueError):
        manager.delete_fork(identifier)



def test_inference_configuration_is_not_shared():
    from core.inference.engine import InferenceEngine
    first = InferenceEngine(mode="baseline")
    second = InferenceEngine(mode="finetuned", model_path="test-model")
    assert first is not second
    assert first.mode == "baseline"
    assert second.model_path == "test-model"


def test_keyword_fallback(tmp_path, monkeypatch):
    import core.memory.episodic as episodic
    monkeypatch.setattr(episodic, "encoder", None)
    mem = EpisodicMemoryController(tmp_path / "episodes.jsonl")
    mem.add("coffee morning", "user")
    mem.add("rain afternoon", "user")
    assert mem.search("coffee")[0].content == "coffee morning"


def test_swarm_latency_is_recorded(monkeypatch):
    from core.config.settings import settings
    from core.orchestration.lattice import MnemosLattice
    monkeypatch.setattr(settings, "SWARM_ENABLED", True)
    lattice = MnemosLattice()
    node = lattice.peers[0]["id"]

    async def generate(*args, **kwargs):
        return {node: "answer"}, {node: True}, {node: 25.0}

    monkeypatch.setattr(lattice.engine, "swarm_generate", generate)
    assert asyncio.run(lattice.dispatch_to_swarm(["question"])) == {node: "answer"}
    assert lattice.get_lattice_status()["node_health"][node]["avg_latency"] == 25.0
