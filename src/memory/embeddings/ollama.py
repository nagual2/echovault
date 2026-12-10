import httpx
from memory.embeddings.base import EmbeddingProvider


def _normalize_model_name(name: str) -> str:
    return name.split(":", 1)[0] if name else ""


def is_model_loaded(model: str, base_url: str, timeout: float = 0.5) -> bool:
    try:
        resp = httpx.get(f"{base_url.rstrip('/')}/api/ps", timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        return False

    models = data.get("models") or []
    target = _normalize_model_name(model)
    for entry in models:
        name = _normalize_model_name(entry.get("name") or entry.get("model") or "")
        if name == target:
            return True
    return False


# Cold-model load on a busy host can take 27s+; a timeout at or above the
# 30s MCP client limit turns a slow save into a detached tool call (the
# record is persisted before embed, but the agent sees a failure and may
# retry, creating duplicates). Keep the embed bounded well below that.
EMBED_TIMEOUT = 15.0


class OllamaEmbedding(EmbeddingProvider):
    def __init__(self, model: str = "nomic-embed-text",
                 base_url: str = "http://localhost:11434",
                 timeout: float = EMBED_TIMEOUT):
        self.model = model
        self.base_url = base_url
        self.timeout = timeout

    def embed(self, text: str) -> list[float]:
        resp = httpx.post(
            f"{self.base_url}/api/embeddings",
            json={"model": self.model, "prompt": text},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()["embedding"]
