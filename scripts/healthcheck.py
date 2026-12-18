"""Health check used by PowerShell launchers (avoid PS -c quote stripping).

Exit 0 = healthy, 1 = /health says not ok, 2 = unreachable.
`--json` prints the payload for callers that want metrics.
"""

import json
import sys
import urllib.request

URL = "http://127.0.0.1:8080/health"


def main() -> int:
    try:
        with urllib.request.urlopen(URL, timeout=5) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        if "--json" in sys.argv:
            print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    if "--json" in sys.argv:
        print(json.dumps(data, ensure_ascii=False))
    return 0 if data.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
