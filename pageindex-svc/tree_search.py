"""
Tree-traversal search using Ollama's OpenAI-compatible chat API.

This reimplements the PageIndex query algorithm:
  1. Show the LLM the document tree (titles + summaries)
  2. LLM identifies relevant node IDs
  3. Extract content from those nodes
  4. LLM generates a grounded answer
"""

import json
import os
import re

import httpx

OLLAMA_BASE_URL = os.getenv("OPENAI_BASE_URL", "http://ollama:11434/v1")
OLLAMA_MODEL    = os.getenv("OLLAMA_MODEL", "mistral")


# ── Helpers ──────────────────────────────────────────────────────────────────

_BAD_SUMMARY = "does not contain any information"


def _good_content(node: dict) -> str:
    """Return node content, treating LLM-generated placeholder text as empty."""
    raw = node.get("prefix_summary") or node.get("summary") or ""
    return "" if _BAD_SUMMARY in raw else raw


def flatten_nodes(node: dict, level: int = 0, parent_id: str = "") -> list[dict]:
    """DFS-flatten a PageIndex tree into a list of node dicts."""
    result = []
    if not isinstance(node, dict):
        return result
    nid = node.get("node_id", "")
    result.append({
        "id":        nid,
        "title":     node.get("title", ""),
        "summary":   _good_content(node),
        "start":     node.get("start_index"),
        "end":       node.get("end_index"),
        "level":     level,
        "parent_id": parent_id,
    })
    for child in node.get("nodes", []):
        result.extend(flatten_nodes(child, level + 1, parent_id=nid))
    return result


def _collect_subtree_content(node: dict) -> list[str]:
    """Collect title + content from a node and all its descendants."""
    parts = []
    title   = node.get("title", "")
    content = _good_content(node)
    if title:
        parts.append(f"### {title}")
    if content:
        parts.append(content)
    for child in node.get("nodes", []):
        parts.extend(_collect_subtree_content(child))
    return parts


def extract_content(node: dict, target_ids: set, parent_map: dict) -> list[str]:
    """
    Recursively collect title + content for any node whose ID is in target_ids.

    If a targeted node has no useful content, walk up its ancestor chain to find
    the nearest ancestor that does have content (e.g. the parent section summary).
    """
    parts = []
    nid = node.get("node_id")
    if nid in target_ids:
        title   = node.get("title", "")
        content = _good_content(node)
        if title:
            parts.append(f"### {title}")
        if content:
            parts.append(content)
        else:
            # No content on this node — include all children for context
            for child in node.get("nodes", []):
                parts.extend(_collect_subtree_content(child))
            # If still nothing, escalate to first ancestor that has content
            if not any(p for p in parts if not p.startswith("###")):
                ancestor_id = parent_map.get(nid)
                while ancestor_id:
                    anc = parent_map.get(f"__node__{ancestor_id}")
                    if anc:
                        anc_content = _good_content(anc)
                        if anc_content:
                            parts.append(anc_content)
                            break
                    ancestor_id = parent_map.get(ancestor_id)
    for child in node.get("nodes", []):
        parts.extend(extract_content(child, target_ids, parent_map))
    return parts


def _build_parent_map(node: dict, parent_id: str = "", acc: dict = None) -> dict:
    """
    Build two maps stored in a single dict:
      parent_map[node_id]            = parent_node_id (str)
      parent_map["__node__node_id"]  = node dict
    """
    if acc is None:
        acc = {}
    nid = node.get("node_id", "")
    if nid:
        acc[nid] = parent_id
        acc[f"__node__{nid}"] = node
    for child in node.get("nodes", []):
        _build_parent_map(child, nid, acc)
    return acc


async def ollama_chat(messages: list[dict], temperature: float = 0.0) -> str:
    """Single chat-completions call against Ollama."""
    async with httpx.AsyncClient(timeout=600) as client:
        resp = await client.post(
            f"{OLLAMA_BASE_URL}/chat/completions",
            json={
                "model":       OLLAMA_MODEL,
                "messages":    messages,
                "temperature": temperature,
            },
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]


# ── Public API ───────────────────────────────────────────────────────────────

async def search_document(query: str, tree: dict, filename: str) -> dict:
    """
    Search a single document tree.

    PageIndex saves output as {"doc_name": ..., "structure": [node, ...]}
    or directly as a node dict — handle both.

    Returns:
        {
            "answer": str,
            "sources": [{"title": str, "node_id": str}]
        }
    """
    # Unwrap PageIndex's {"doc_name":..., "structure":[...]} envelope
    if "structure" in tree:
        roots = tree["structure"]
        if not isinstance(roots, list):
            roots = [roots]
    else:
        roots = [tree]

    nodes = []
    parent_map: dict = {}
    for root in roots:
        nodes.extend(flatten_nodes(root))
        _build_parent_map(root, acc=parent_map)
    if not nodes:
        return {"answer": "Document has no indexed content.", "sources": []}

    # ── Stage 1: identify relevant nodes ────────────────────────────────────
    # Filter placeholder LLM summaries; truncate to keep outline concise
    outline_lines = []
    for n in nodes:
        if not (n.get("id") and n.get("title")):
            continue
        s = (n["summary"] or "")[:150]
        s = s.splitlines()[0] if s else ""
        outline_lines.append(f"[{n['id']}] {n['title']}: {s}")
    outline = "\n".join(outline_lines)

    selection_prompt = (
        f"Document outline (node ID — title: brief description):\n{outline}\n\n"
        f"Question: {query}\n\n"
        f"Which node IDs contain information to answer this question? "
        f"Reply with ONLY a JSON array of IDs, e.g. [\"0000\",\"0002\"]. "
        f"If none match, reply []."
    )

    raw = await ollama_chat([{"role": "user", "content": selection_prompt}])

    relevant_ids: list[str] = []
    # Match the first JSON array in the response (handles leading text)
    m = re.search(r"\[.*?\]", raw, re.DOTALL)
    if m:
        try:
            relevant_ids = json.loads(m.group())
        except json.JSONDecodeError:
            pass


    # ── Stage 2: extract context ─────────────────────────────────────────────
    if relevant_ids:
        content_parts = []
        for root in roots:
            content_parts.extend(extract_content(root, set(relevant_ids), parent_map))
        context = "\n".join(content_parts).strip()
    else:
        # Fall back to all nodes that have good content
        fallback = [
            f"### {n['title']}\n{n['summary']}"
            for n in nodes
            if n.get("summary") and n.get("title")
        ]
        context = "\n\n".join(fallback)

    if not context:
        return {
            "answer":  "No relevant content found in this document.",
            "sources": [],
        }

    # ── Stage 3: generate answer ──────────────────────────────────────────────
    answer_prompt = (
        f"You are answering a question using content extracted from '{filename}'.\n\n"
        f"CONTENT:\n{context}\n\n"
        f"QUESTION: {query}\n\n"
        f"Give a clear, accurate answer based only on the content above. "
        f"If the content doesn't contain a full answer, say so honestly."
    )
    answer = await ollama_chat(
        [{"role": "user", "content": answer_prompt}],
        temperature=0.1,
    )

    # Build source list from matched nodes
    id_set = set(relevant_ids)
    sources = [
        {"title": n["title"], "node_id": n["id"]}
        for n in nodes
        if n.get("id") in id_set and n.get("title")
    ]

    return {"answer": answer, "sources": sources}
