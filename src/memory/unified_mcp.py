"""MCP server tools for unified memory.

Since A3 (2026-12-10) the memory_unified_* tools are backed by the
durable legacy store (index.db + vault/*.md) — the same storage as
memory_save/memory_search. The former 3-tier store was volatile
(Fast = :memory: of the MCP process; the migration loop was never
started), so records died with the session. 'tier' values in responses
are kept for API compatibility and read "legacy".
"""

import json
from typing import Optional

from mcp.server import Server
from mcp.types import TextContent, Tool

from memory.unified import (
    UnifiedMemoryService,
    create_unified_memory,
)
from memory.rollback import (
    RollbackManager,
    FeatureState,
    get_manager,
)
from memory.config import get_memory_home
from memory.core import MemoryService
from memory.models import RawMemoryInput


# Global service instance (tier store; kept for rollback/experiments only)
_unified_service: Optional[UnifiedMemoryService] = None

def get_unified_service() -> UnifiedMemoryService:
    """Get or create unified memory service."""
    global _unified_service
    if _unified_service is None:
        _unified_service = create_unified_memory()
    return _unified_service


# Durable store behind the memory_unified_* tools (A3 2026-12-10)
_legacy_service: Optional[MemoryService] = None

def get_legacy_service() -> MemoryService:
    """Get or create the durable memory service for unified_* tools."""
    global _legacy_service
    if _legacy_service is None:
        _legacy_service = MemoryService(memory_home=get_memory_home())
    return _legacy_service

def reset_legacy_service() -> None:
    """Drop the cached durable service (tests; simulates process restart)."""
    global _legacy_service
    _legacy_service = None


UNIFIED_SEARCH_DESCRIPTION = """Search unified memory system (durable store).

Searches the same durable storage as memory_search (index.db + vault).
Results survive process restarts and are never expired."""

UNIFIED_ASYNC_SEARCH_DESCRIPTION = """Async search in Slow tier (semantic, archive).

Non-blocking search that returns results via callback.
Uses semantic embeddings for matching. Results arrive later."""

UNIFIED_SAVE_DESCRIPTION = """Save to unified memory (durable store).

Writes to the same durable storage as memory_save (index.db + vault/*.md).
Records survive process restarts and are never expired. (A3 2026-12-10:
the volatile tier store is retired — it lost records on session end.)"""

UNIFIED_CONTEXT_DESCRIPTION = """Get context from unified memory (durable store).

Retrieves recent memories for context injection from the durable storage.
Faster than search - no query processing needed."""

ROLLBACK_STATUS_DESCRIPTION = """Check rollback system status.

Shows current feature flags, error rates, and backup status.
Use to verify system health before enabling unified memory."""

ROLLBACK_ENABLE_DESCRIPTION = """Enable unified memory system.

Stages:
- shadow: Write to both systems (safe testing)
- canary: 10% traffic to new system (gradual rollout)
- enabled: Full unified system

Use with caution - always backup first!"""

ROLLBACK_EMERGENCY_DESCRIPTION = """Emergency rollback to legacy system.

Instantly disables unified memory and restores legacy mode.
Use if unified system shows errors or performance issues."""


def create_unified_tools(server: Server, rollback_manager: Optional[RollbackManager] = None):
    """Add unified memory tools to MCP server."""
    
    manager = rollback_manager or get_manager()
    
    @server.list_tools()
    async def list_tools():
        tools = []
        
        # Only add unified tools if enabled
        if manager.should_use_unified():
            tools.extend([
                Tool(
                    name="memory_unified_search",
                    description=UNIFIED_SEARCH_DESCRIPTION,
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "Search query"},
                            "limit": {"type": "integer", "default": 5, "description": "Max results"},
                            "project": {"type": "string", "description": "Filter by project"},
                        },
                        "required": ["query"],
                    },
                ),
                Tool(
                    name="memory_unified_context",
                    description=UNIFIED_CONTEXT_DESCRIPTION,
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "limit": {"type": "integer", "default": 10, "description": "Max memories"},
                            "project": {"type": "string", "description": "Filter by project"},
                        },
                    },
                ),
                Tool(
                    name="memory_unified_save",
                    description=UNIFIED_SAVE_DESCRIPTION,
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "Memory title"},
                            "what": {"type": "string", "description": "Core content (1-2 sentences)"},
                            "why": {"type": "string", "description": "Reasoning"},
                            "impact": {"type": "string", "description": "What changed"},
                            "tags": {"type": "array", "items": {"type": "string"}},
                            "category": {"type": "string", "enum": ["decision", "bug", "pattern", "learning", "context"]},
                            "project": {"type": "string", "description": "Project name"},
                            "details": {"type": "string", "description": "Full context"},
                        },
                        "required": ["title", "what"],
                    },
                ),
            ])
        
        # Rollback management tools (always available)
        tools.extend([
            Tool(
                name="memory_rollback_status",
                description=ROLLBACK_STATUS_DESCRIPTION,
                inputSchema={"type": "object", "properties": {}},
            ),
            Tool(
                name="memory_rollback_enable",
                description=ROLLBACK_ENABLE_DESCRIPTION,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "stage": {
                            "type": "string",
                            "enum": ["shadow", "canary", "enabled"],
                            "description": "Rollout stage"
                        },
                    },
                    "required": ["stage"],
                },
            ),
            Tool(
                name="memory_rollback_emergency",
                description=ROLLBACK_EMERGENCY_DESCRIPTION,
                inputSchema={"type": "object", "properties": {}},
            ),
        ])
        
        return tools
    
    @server.call_tool()
    async def call_tool(name: str, arguments: dict):
        try:
            if name == "memory_unified_search":
                return await handle_unified_search(**arguments)
            elif name == "memory_unified_context":
                return await handle_unified_context(**arguments)
            elif name == "memory_unified_save":
                return await handle_unified_save(**arguments)
            elif name == "memory_rollback_status":
                return await handle_rollback_status()
            elif name == "memory_rollback_enable":
                return await handle_rollback_enable(**arguments)
            elif name == "memory_rollback_emergency":
                return await handle_rollback_emergency()
            else:
                return [TextContent(type="text", text=json.dumps({"error": f"Unknown tool: {name}"}))]
        except Exception as e:
            # Record error for rollback monitoring
            manager.record_error(e)
            return [TextContent(type="text", text=json.dumps({
                "error": str(e),
                "type": type(e).__name__
            }))]


async def handle_unified_search(
    query: str,
    limit: int = 5,
    project: Optional[str] = None
) -> list[TextContent]:
    """Handle unified memory search (durable store)."""
    service = get_legacy_service()

    results = service.search(query, limit=limit, project=project)

    # Format results (rows are memories-table dicts; tags is a JSON string)
    formatted = []
    for row in results:
        tags = row.get("tags") or []
        if isinstance(tags, str):
            try:
                tags = json.loads(tags)
            except (ValueError, TypeError):
                tags = []
        formatted.append({
            "id": row.get("id"),
            "title": row.get("title"),
            "what": row.get("what"),
            "tier": "legacy",
            "timestamp": row.get("created_at"),
            "tags": tags,
            "project": row.get("project"),
            "score": row.get("score"),
        })

    return [TextContent(type="text", text=json.dumps({
        "results": formatted,
        "count": len(formatted),
        "query": query,
        "tier": "legacy"
    }, indent=2))]


async def handle_unified_context(
    limit: int = 10,
    project: Optional[str] = None
) -> list[TextContent]:
    """Handle unified memory context retrieval (durable store)."""
    service = get_legacy_service()

    pointers, total = service.get_context(limit=limit, project=project)

    formatted = []
    for row in pointers:
        tags = row.get("tags") or []
        if isinstance(tags, str):
            try:
                tags = json.loads(tags)
            except (ValueError, TypeError):
                tags = []
        formatted.append({
            "id": row.get("id"),
            "title": row.get("title"),
            "category": row.get("category"),
            "tags": tags,
            "tier": "legacy",
        })

    return [TextContent(type="text", text=json.dumps({
        "context": formatted,
        "count": len(formatted),
        "total": total,
    }, indent=2))]


async def handle_unified_save(
    title: str,
    what: str,
    why: Optional[str] = None,
    impact: Optional[str] = None,
    tags: Optional[list] = None,
    category: Optional[str] = None,
    project: Optional[str] = None,
    details: Optional[str] = None,
) -> list[TextContent]:
    """Handle unified memory save (durable store)."""
    service = get_legacy_service()

    raw = RawMemoryInput(
        title=title,
        what=what,
        why=why,
        impact=impact,
        tags=tags or [],
        category=category,
        details=details,
    )
    result = service.save(raw, project=project)

    return [TextContent(type="text", text=json.dumps({
        "status": "saved",
        "id": result.get("id"),
        "tier": "legacy",
        "title": title,
        "file_path": result.get("file_path"),
        "action": result.get("action"),
    }, indent=2))]


async def handle_rollback_status() -> list[TextContent]:
    """Handle rollback status check."""
    manager = get_manager()
    status = manager.get_status()
    
    return [TextContent(type="text", text=json.dumps(status, indent=2))]


async def handle_rollback_enable(stage: str) -> list[TextContent]:
    """Handle rollback enable command."""
    from memory.rollback import enable_shadow_mode, enable_canary, enable_unified
    
    if stage == "shadow":
        enable_shadow_mode()
    elif stage == "canary":
        enable_canary()
    elif stage == "enabled":
        enable_unified()
    
    return [TextContent(type="text", text=json.dumps({
        "status": "enabled",
        "stage": stage,
        "message": f"Unified memory system now in {stage} mode"
    }, indent=2))]


async def handle_rollback_emergency() -> list[TextContent]:
    """Handle emergency rollback."""
    from memory.rollback import rollback
    
    rollback()
    
    return [TextContent(type="text", text=json.dumps({
        "status": "emergency_rollback",
        "message": "Unified memory system disabled. Using legacy mode.",
        "action_required": "Investigate errors and restore from backup if needed"
    }, indent=2))]


def patch_mcp_server(existing_server: Server, rollback_manager: Optional[RollbackManager] = None):
    """Patch existing MCP server with unified memory tools."""
    create_unified_tools(existing_server, rollback_manager)
    return existing_server
