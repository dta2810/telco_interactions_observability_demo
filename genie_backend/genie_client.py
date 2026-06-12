"""Databricks Genie Conversation API client.

Wraps the REST API at /api/2.0/genie/spaces/{space_id} with:
  - start-conversation
  - poll messages until COMPLETED/FAILED/CANCELLED
  - extract text + SQL + tabular rows from attachments

Returns a uniform dict: {answer, sql, rows, conversation_id, message_id, error}.
"""
from __future__ import annotations

import time
from typing import Any, Optional

import httpx

from .auth import get_host_and_headers


def _empty(error: Optional[str] = None) -> dict[str, Any]:
    return {
        "answer": "",
        "sql": None,
        "rows": [],
        "conversation_id": None,
        "message_id": None,
        "error": error,
    }


def genie_query(
    space_id: str,
    question: str,
    *,
    conversation_id: Optional[str] = None,
    timeout_s: int = 90,
    poll_interval_s: float = 2.0,
    max_rows: int = 50,
) -> dict[str, Any]:
    """Ask a Genie space a question and return the structured response.

    Args:
        space_id: Genie space ID (the UUID after /genie/rooms/ in the UI URL).
        question: Natural-language question.
        conversation_id: If provided, continues an existing conversation
            instead of starting a new one. Use this to keep follow-up context.
        timeout_s: Max seconds to wait for the answer.
        poll_interval_s: How often to poll while the message is pending.
        max_rows: Cap on rows returned (Genie itself returns up to its own
            statement-result limit; this just trims for the client).
    """
    if not space_id:
        return _empty("space_id not configured")

    host, headers = get_host_and_headers()
    base = f"{host}/api/2.0/genie/spaces/{space_id}"

    try:
        if conversation_id:
            url = f"{base}/conversations/{conversation_id}/messages"
            r = httpx.post(url, headers=headers, json={"content": question}, timeout=30.0)
        else:
            url = f"{base}/start-conversation"
            r = httpx.post(url, headers=headers, json={"content": question}, timeout=30.0)

        if r.status_code != 200:
            return _empty(f"start {r.status_code}: {r.text[:200]}")

        data = r.json()
        conv_id = conversation_id or data.get("conversation_id")
        msg_id = data.get("message_id") or (data.get("message") or {}).get("id")
        if not (conv_id and msg_id):
            return _empty(f"missing conv/msg id in response: {data}")

        msg: dict[str, Any] = {}
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            time.sleep(poll_interval_s)
            mr = httpx.get(
                f"{base}/conversations/{conv_id}/messages/{msg_id}",
                headers=headers,
                timeout=30.0,
            )
            if mr.status_code != 200:
                continue
            msg = mr.json()
            if msg.get("status") in ("COMPLETED", "FAILED", "CANCELLED"):
                break

        status = msg.get("status")
        if status != "COMPLETED":
            return {
                **_empty(f"status={status}: {msg.get('error') or ''}"),
                "conversation_id": conv_id,
                "message_id": msg_id,
            }

        # Genie often returns the query's `description` as a RESTATEMENT of the question ("You want to see…").
        # Use the real TEXT attachment(s) as the answer; fall back to the query description only if there's none.
        text_parts: list[str] = []
        sql_text: Optional[str] = None
        query_attachment_id: Optional[str] = None
        query_desc = ""
        for att in msg.get("attachments") or []:
            if "text" in att:
                content = (att.get("text", {}) or {}).get("content", "")
                if content:
                    text_parts.append(content)
            if "query" in att:
                q = att.get("query") or {}
                sql_text = q.get("query")
                query_attachment_id = att.get("attachment_id")
                query_desc = q.get("description") or query_desc
        answer_text = "\n".join(text_parts).strip() or query_desc

        rows: list[dict[str, Any]] = []
        if sql_text and query_attachment_id:
            try:
                qr = httpx.get(
                    f"{base}/conversations/{conv_id}/messages/{msg_id}"
                    f"/attachments/{query_attachment_id}/query-result",
                    headers=headers,
                    timeout=30.0,
                )
                if qr.status_code == 200:
                    qd = qr.json()
                    stmt = qd.get("statement_response") or {}
                    result = stmt.get("result") or {}
                    manifest = stmt.get("manifest") or {}
                    schema = manifest.get("schema") or {}
                    cols = [c.get("name") for c in (schema.get("columns") or [])]
                    for row in (result.get("data_array") or [])[:max_rows]:
                        rows.append(dict(zip(cols, row)))
            except Exception:
                pass

        return {
            "answer": answer_text.strip(),
            "sql": sql_text,
            "rows": rows,
            "conversation_id": conv_id,
            "message_id": msg_id,
            "error": None,
        }

    except Exception as e:
        return _empty(f"{type(e).__name__}: {e}")
