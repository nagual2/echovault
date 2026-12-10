"""A3 tests: unified_* MCP tools must use the durable legacy store.

Regression (2026-12-10): unified_save wrote the volatile tier store
(Fast = :memory: of the MCP process; the Fast->Medium->Slow migration
loop was never started), so records died with the session. The unified
tools must now write/search the same durable store as memory_save
(index.db + vault/*.md) and report tier="legacy".
"""

import asyncio
import json
import sqlite3

import pytest

from memory.unified_mcp import (
    handle_unified_context,
    handle_unified_save,
    handle_unified_search,
    reset_legacy_service,
)


@pytest.fixture
def a3_home(tmp_path, monkeypatch):
    """Fresh MEMORY_HOME per test; reset the cached service."""
    monkeypatch.setenv("MEMORY_HOME", str(tmp_path))
    reset_legacy_service()
    yield tmp_path
    reset_legacy_service()


def _run(coro):
    return asyncio.run(coro)


def _save_probe(project="proj-a3"):
    resp = _run(handle_unified_save(
        title="A3 Durability Probe",
        what="Must survive process restarts via the durable store",
        tags=["a3", "test"],
        project=project,
    ))
    return json.loads(resp[0].text)


def test_unified_save_writes_durable_vault(a3_home):
    out = _save_probe()
    assert out["status"] == "saved"
    assert out["id"]
    assert out["tier"] == "legacy"
    assert "proj-a3" in out["file_path"]

    # vault markdown exists and contains the record
    vault_file = a3_home / "vault" / "proj-a3" / out["file_path"].split("/")[-1]
    assert vault_file.exists(), f"vault file missing: {vault_file}"
    assert "A3 Durability Probe" in vault_file.read_text(encoding="utf-8")


def test_unified_save_lands_in_index_db(a3_home):
    out = _save_probe()
    con = sqlite3.connect(str(a3_home / "index.db"))
    try:
        rows = con.execute(
            "SELECT id FROM memories WHERE title = 'A3 Durability Probe'"
        ).fetchall()
    finally:
        con.close()
    assert rows and rows[0][0] == out["id"]


def test_unified_search_finds_saved_record(a3_home):
    _save_probe()
    resp = _run(handle_unified_search(query="Durability Probe", limit=5))
    out = json.loads(resp[0].text)
    assert out["count"] >= 1
    assert any(r["title"] == "A3 Durability Probe" for r in out["results"])


def test_unified_save_survives_service_reset(a3_home):
    """Simulates an MCP process restart: cached service dropped, data stays."""
    _save_probe()
    reset_legacy_service()
    resp = _run(handle_unified_search(query="Durability Probe", limit=5))
    out = json.loads(resp[0].text)
    assert out["count"] >= 1


def test_unified_context_returns_durable_records(a3_home):
    _save_probe()
    resp = _run(handle_unified_context(limit=10, project="proj-a3"))
    out = json.loads(resp[0].text)
    assert out["count"] >= 1
    assert any(m["title"] == "A3 Durability Probe" for m in out["context"])
