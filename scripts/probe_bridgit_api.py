import json
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen


def load_api_key() -> str:
    for line in Path(".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("BRIDGIT_API_KEY="):
            value = line.split("=", 1)[1].strip().strip('"').strip("'")
            if value:
                return value
    raise RuntimeError("BRIDGIT_API_KEY is not configured")


def request(method: str, params: dict[str, Any]) -> dict[str, Any]:
    url = f"https://app.bridgit.me/api/public/v3/{method}?{urlencode(params)}"
    try:
        with urlopen(url, timeout=30) as response:
            return json.loads(response.read(2 * 1024 * 1024).decode("utf-8"))
    except HTTPError as error:
        return {"http_status": error.code}
    except URLError as error:
        return {"network_error": type(error.reason).__name__}


def main() -> None:
    data = request("account/my", {"api_key": load_api_key()})
    accounts = data.get("accounts")
    result: dict[str, Any] = {"status": data.get("status")}
    if isinstance(accounts, list):
        result["accounts"] = [
            {"login": item.get("login"), "status": item.get("status")}
            for item in accounts
            if isinstance(item, dict)
        ]
    elif "http_status" in data:
        result["http_status"] = data["http_status"]
    elif "network_error" in data:
        result["network_error"] = data["network_error"]
    else:
        result["message"] = data.get("message")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
