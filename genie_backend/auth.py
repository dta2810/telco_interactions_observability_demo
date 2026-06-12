"""Databricks workspace auth helper.

Works both inside a Databricks App (uses the app's Service Principal automatically)
and locally (falls back to ~/.databrickscfg or DATABRICKS_HOST / DATABRICKS_TOKEN env).
"""
from functools import lru_cache
from databricks.sdk import WorkspaceClient


@lru_cache(maxsize=1)
def get_workspace_client() -> WorkspaceClient:
    return WorkspaceClient()


def get_host_and_headers() -> tuple[str, dict[str, str]]:
    """Return (host_without_trailing_slash, auth_headers) for raw HTTP calls."""
    w = get_workspace_client()
    headers = w.config.authenticate()
    return w.config.host.rstrip("/"), headers
