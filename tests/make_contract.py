"""Rebuild api_570.json from InvenTree's published schema (needs PyYAML):

    python tests/make_contract.py api.yaml

from https://raw.githubusercontent.com/inventree/schema/main/export/570/api.yaml
"""

import json
import re
import sys
from pathlib import Path

PREFIXES = ("attachment", "audit", "background-task", "barcode", "bom", "build", "company", "data-output",
            "generic", "label", "note", "order", "parameter", "part", "pricing", "project-code",
            "report", "settings/global", "stock", "tag", "units", "user/me", "user/owner")


def main(schema_file):
    import yaml

    schema = yaml.safe_load(Path(schema_file).read_text())
    components = schema["components"]["schemas"]

    def deref(node):
        if "allOf" in node:
            node = node["allOf"][0]
        return components[node["$ref"].split("/")[-1]] if "$ref" in node else node

    def fields(node, depth=0):
        out = {}
        for name, value in deref(node).get("properties", {}).items():
            if value.get("readOnly"):
                continue
            inner = deref(value)
            nested = (depth == 0 and inner.get("type") == "array"
                      and "properties" in deref(inner["items"]))
            out[name] = fields(inner["items"], 1) if nested else None
        return out

    contract = {}
    for path, operations in schema["paths"].items():
        url = re.sub(r"\{[^}]+\}", "{}", path.removeprefix("/api/"))
        if not url.startswith(PREFIXES):
            continue
        for method, operation in operations.items():
            if method == "get":
                contract[f"GET {url}"] = sorted(
                    q["name"] for q in operation.get("parameters", [])
                    if q["in"] == "query")
            elif method in ("post", "patch"):
                content = operation.get("requestBody", {}).get("content", {})
                body = content.get("application/json") or next(iter(content.values()), None)
                contract[f"{method.upper()} {url}"] = (
                    fields(body["schema"]) if body else {})
    out = Path(__file__).with_name("api_570.json")
    out.write_text(json.dumps(contract, sort_keys=True, separators=(",", ":"))
                   .replace('},"', '},\n"').replace('],"', '],\n"') + "\n")
    print(f"{len(contract)} operations -> {out.name}")


if __name__ == "__main__":
    main(sys.argv[1])
