"""Print every dashboard panel query as a recording rule for promtool.

promtool check rules validates PromQL that a Grafana dashboard uses.
The dashboard JSON is the only input, so a typo in a panel query fails
CI instead of drawing an empty panel in production.
"""

from __future__ import annotations

import json
import sys


def walk(obj: object):
    """Yield every dict nested in obj."""
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from walk(value)
    elif isinstance(obj, list):
        for item in obj:
            yield from walk(item)


def main() -> int:
    dashboard_path = sys.argv[1]
    with open(dashboard_path, encoding="utf-8") as handle:
        dashboard = json.load(handle)

    exprs: list[str] = []
    for node in walk(dashboard):
        if node.get("expr"):
            expr = str(node["expr"]).strip()
            if expr not in exprs:
                exprs.append(expr)

    rules = [
        {"record": f"dashboard:panel:{i}", "expr": expr} for i, expr in enumerate(exprs)
    ]
    print(json.dumps({"groups": [{"name": "dashboard", "rules": rules}]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
