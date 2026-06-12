#!/usr/bin/env python3
"""Config loader — single source of truth for every script. Edit config.yaml, not this file.

    from config import CATALOG, SCHEMA, MODEL, WAREHOUSE_ID, PROFILE, HOST, GENIE_SPACE_ID, N
"""
import os, yaml

_HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(_HERE, "config.yaml")) as fp:
    CFG = yaml.safe_load(fp)

CATALOG = CFG["unity_catalog"]["catalog"]
SCHEMA = CFG["unity_catalog"].get("schema", "contact_center_observability")
MODEL = CFG["model"]["endpoint"]
WAREHOUSE_ID = CFG["databricks"]["warehouse_id"]
PROFILE = CFG["databricks"]["profile"]
HOST = CFG["databricks"]["host"].rstrip("/")
GENIE_SPACE_ID = ((CFG.get("genie") or {}).get("space_id") or "") or os.environ.get("GENIE_SPACE_ID", "")
N = int((CFG.get("generation") or {}).get("n", 150))

if __name__ == "__main__":
    print(f"host={HOST}\nprofile={PROFILE}\nwarehouse={WAREHOUSE_ID}\ncatalog={CATALOG}\nschema={SCHEMA}\nmodel={MODEL}\ngenie_space={GENIE_SPACE_ID or '(none — will create)'}")
