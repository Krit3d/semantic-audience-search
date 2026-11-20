import asyncio
import json
import logging
import random
from typing import Any
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)


class BridgitAPIError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        error_code: int | None = None,
        result: str | None = None,
        field: str | None = None,
        provider_message: str | None = None,
        provider_explain: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.result = result
        self.field = field
        self.provider_message = provider_message
        self.provider_explain = provider_explain


class BridgitTimeoutError(BridgitAPIError):
    def __init__(self) -> None:
        super().__init__("Bridgit request timed out", status_code=504)


class BridgitClient:
    def __init__(
        self,
        api_key: str,
        account_login: str | None = None,
        base_url: str = "https://app.bridgit.me/api/public/v3/",
        timeout: float = 30.0,
        get_retries: int = 3,
        client: httpx.AsyncClient | None = None,
        web_api_key: str | None = None,
        web_cookie: str | None = None,
        web_timeout: float = 90.0,
    ) -> None:
        normalized_base_url = base_url.rstrip("/")
        parsed_base_url = urlparse(normalized_base_url)
        if parsed_base_url.scheme != "https" and client is None:
            raise ValueError("Bridgit base URL must use HTTPS")
        self._api_key = api_key
        self._account_login = self._clean_login(account_login) if account_login else None
        self._base_url = normalized_base_url
        self._web_origin = f"{parsed_base_url.scheme}://{parsed_base_url.netloc}"
        self._web_api_key = web_api_key
        self._web_cookie = web_cookie
        self._web_timeout = web_timeout
        self._get_retries = max(0, min(get_retries, 3))
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(timeout, connect=min(timeout, 10.0)),
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=50),
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> "BridgitClient":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    @staticmethod
    def _clean_login(login: str) -> str:
        return login.strip().lstrip("@").lower()

    @staticmethod
    def _payload_error(data: dict[str, Any], fallback: str) -> BridgitAPIError:
        error_code = data.get("error_code")
        raw_result = data.get("result")
        explain = data.get("explain")
        message = data.get("message")
        result = raw_result if isinstance(raw_result, str) else explain if explain in {"already1", "already2"} else None
        field = explain if message == "missed_params" and isinstance(explain, str) else None
        safe_message = "Bridgit rejected the request"
        if message == "missed_params":
            safe_message = "Bridgit reported a missing parameter"
        elif result == "already1":
            safe_message = "This profile is already added by your team"
        elif result == "already2":
            safe_message = "This profile is used by another team"
        return BridgitAPIError(
            safe_message if fallback == "" else fallback,
            error_code=error_code if isinstance(error_code, int) else None,
            result=result,
            field=field,
            provider_message=message if isinstance(message, str) else None,
            provider_explain=explain if isinstance(explain, str) else None,
        )

    @staticmethod
    def _ensure_success(data: dict[str, Any]) -> dict[str, Any]:
        if data.get("status") != "success":
            raise BridgitClient._payload_error(data, "")
        return data

    @staticmethod
    def _log_response(method: str, path: str, http_status: int, data: dict[str, Any] | None) -> None:
        provider_status = data.get("status") if data else None
        details = (
            method,
            path,
            http_status,
            provider_status,
            data.get("error_code") if data else None,
            data.get("message") if data else None,
            data.get("result") if data and isinstance(data.get("result"), (str, int, float)) else None,
            data.get("explain") if data else None,
        )
        if http_status != 200 or provider_status != "success":
            logger.warning(
                "Bridgit response method=%s path=%s http_status=%s status=%s error_code=%s message=%s result=%s explain=%s",
                *details,
            )
        else:
            logger.info(
                "Bridgit response method=%s path=%s http_status=%s status=%s error_code=%s message=%s result=%s explain=%s",
                *details,
            )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        query: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        is_get = method == "GET"
        attempts = self._get_retries + 1 if is_get else 1
        request_timeout = timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT
        for attempt in range(attempts):
            try:
                if is_get:
                    response = await self._client.get(
                        path,
                        params=payload,
                        headers=headers,
                        timeout=request_timeout,
                    )
                else:
                    response = await self._client.post(
                        path,
                        data=payload,
                        params=query,
                        headers=headers,
                        timeout=request_timeout,
                    )
            except httpx.TimeoutException:
                logger.warning("Bridgit timeout method=%s path=%s attempt=%s", method, path, attempt + 1)
                if attempt + 1 < attempts:
                    await self._backoff(attempt)
                    continue
                raise BridgitTimeoutError() from None
            except httpx.HTTPError as error:
                logger.warning(
                    "Bridgit transport error method=%s path=%s attempt=%s error_type=%s",
                    method,
                    path,
                    attempt + 1,
                    type(error).__name__,
                )
                if is_get and attempt + 1 < attempts:
                    await self._backoff(attempt)
                    continue
                raise BridgitAPIError("Bridgit is unavailable") from None
            if response.status_code != 200:
                try:
                    error_data = response.json()
                except (ValueError, TypeError):
                    error_data = None
                self._log_response(method, path, response.status_code, error_data if isinstance(error_data, dict) else None)
                if is_get and response.status_code in {500, 502, 504} and attempt + 1 < attempts:
                    await self._backoff(attempt)
                    continue
                if response.status_code == 504 and is_get:
                    raise BridgitTimeoutError()
                if response.status_code == 400 and isinstance(error_data, dict):
                    raise BridgitClient._payload_error(error_data, "")
                raise BridgitAPIError(
                    f"Bridgit returned HTTP {response.status_code}",
                    status_code=502,
                )
            try:
                data = response.json()
            except (ValueError, TypeError):
                self._log_response(method, path, response.status_code, None)
                raise BridgitAPIError("Bridgit returned invalid JSON") from None
            if not isinstance(data, dict):
                self._log_response(method, path, response.status_code, None)
                raise BridgitAPIError("Bridgit returned an unexpected payload")
            self._log_response(method, path, response.status_code, data)
            return data
        raise BridgitAPIError("Bridgit request failed")

    @staticmethod
    async def _backoff(attempt: int) -> None:
        await asyncio.sleep((2**attempt) + random.uniform(0.0, 0.25))

    async def resolve_account_login(self) -> str:
        if self._account_login:
            return self._account_login
        data = self._ensure_success(await self._request("GET", "/account/my", payload={"api_key": self._api_key}))
        accounts = data.get("accounts")
        if not isinstance(accounts, list) or not accounts:
            raise BridgitAPIError("No active accounts found in Bridgit profile")
        chosen: str | None = None
        for account in accounts:
            if not isinstance(account, dict) or not isinstance(account.get("login"), str):
                continue
            candidate = self._clean_login(account["login"])
            if not candidate:
                continue
            if account.get("status") == "ok":
                chosen = candidate
                break
            if chosen is None:
                chosen = candidate
        if chosen is None:
            raise BridgitAPIError("No active accounts found in Bridgit profile")
        self._account_login = chosen
        return chosen

    async def add_account(
        self,
        login: str,
        password: str,
        two_factor: str | None = None,
        country: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "api_key": self._api_key,
            "login": self._clean_login(login),
            "password": password,
        }
        if two_factor is not None:
            payload["two_factor"] = two_factor
        if country is not None:
            payload["country"] = country
        data = self._ensure_success(await self._request("POST", "/account/add2bridgit", payload=payload))
        if data.get("result") != "in_queue":
            raise BridgitAPIError("Bridgit returned an unexpected account state")
        return data

    async def get_account_status(self, login: str | None = None) -> dict[str, Any]:
        target_login = self._clean_login(login) if login else self._account_login
        if not target_login:
            target_login = await self.resolve_account_login()
        data = self._ensure_success(await self._request(
            "GET",
            "/account/currentstatus",
            payload={"api_key": self._api_key, "login": target_login},
        ))
        result = data.get("result")
        if not isinstance(result, str):
            raise BridgitAPIError("Bridgit returned an invalid account status")
        return data

    async def get_accounts(self, login: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"api_key": self._api_key}
        if login is not None:
            payload["login"] = self._clean_login(login)
        return self._ensure_success(await self._request("GET", "/account/my", payload=payload))

    async def update_account(
        self,
        login: str,
        password: str,
        two_factor: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "api_key": self._api_key,
            "login": self._clean_login(login),
            "password": password,
        }
        if two_factor is not None:
            payload["two_factor"] = two_factor
        data = self._ensure_success(await self._request("POST", "/account/update", payload=payload))
        if data.get("result") != "in_queue":
            raise BridgitAPIError("Bridgit returned an unexpected account state")
        return data

    async def remove_account(self, login: str) -> dict[str, Any]:
        data = self._ensure_success(await self._request(
            "POST",
            "/account/remove",
            query={"api_key": self._api_key, "login": self._clean_login(login)},
        ))
        return data

    async def send_direct_message(
        self,
        recipient: str,
        text: str,
        media_url: str | None = None,
        login: str | None = None,
    ) -> list[str]:
        clean_recipient = self._clean_login(recipient)
        full_text = f"{text}\n{media_url}" if media_url else text
        sender_login = self._clean_login(login) if login else self._account_login
        if not sender_login:
            sender_login = await self.resolve_account_login()
        data = self._ensure_success(await self._request(
            "POST",
            "/direct/createlist",
            payload={
                "api_key": self._api_key,
                "login": sender_login,
                "list": clean_recipient,
                "message": full_text,
            },
        ))
        raw_log = data.get("log")
        if not isinstance(raw_log, list):
            raise BridgitAPIError("Bridgit returned an invalid direct response")
        log = [self._clean_login(str(item)) for item in raw_log]
        if clean_recipient not in log:
            raise BridgitAPIError("Recipient was not queued by Bridgit")
        return [str(item) for item in raw_log]

    async def get_direct_stats(
        self,
        login: str | None = None,
        start: int | str | None = None,
        end: int | str | None = None,
    ) -> dict[str, Any]:
        target_login = self._clean_login(login) if login else self._account_login
        if not target_login:
            target_login = await self.resolve_account_login()
        params: dict[str, Any] = {"api_key": self._api_key, "login": target_login}
        start_value = self._coerce_time_param(start)
        if start_value is not None:
            params["start"] = start_value
        end_value = self._coerce_time_param(end)
        if end_value is not None:
            params["end"] = end_value
        return self._ensure_success(await self._request("GET", "/direct/stats", payload=params))

    @staticmethod
    def _coerce_time_param(value: int | str | None) -> int | str | None:
        if value is None:
            return None
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value)
        text = str(value).strip()
        if not text:
            return None
        try:
            return int(float(text))
        except (TypeError, ValueError):
            return text

    async def get_direct_waiting(self, login: str | None = None) -> dict[str, Any]:
        target_login = self._clean_login(login) if login else self._account_login
        if not target_login:
            target_login = await self.resolve_account_login()
        return self._ensure_success(await self._request(
            "GET",
            "/direct/waiting",
            payload={"api_key": self._api_key, "login": target_login},
        ))

    async def _get_public_direct(
        self,
        path: str,
        login: str,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "api_key": self._api_key,
            "login": self._clean_login(login),
        }
        if extra:
            payload.update(extra)
        attempts = self._get_retries + 1
        for attempt in range(attempts):
            data = self._ensure_success(await self._request(
                "GET",
                path,
                payload=payload,
                timeout=self._web_timeout,
            ))
            result = data.get("result")
            if not isinstance(result, dict) or result.get("status") != "error":
                return data
            if attempt + 1 < attempts:
                await self._backoff(attempt)
        raise BridgitAPIError("Bridgit Direct returned an error")

    async def get_direct_inbox(
        self,
        login: str,
        *,
        general: bool = False,
        oldest_cursor: Any | None = None,
    ) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if general:
            extra["general"] = 1
        if oldest_cursor is not None:
            extra["oldest_cursor"] = (
                json.dumps(oldest_cursor, separators=(",", ":"))
                if isinstance(oldest_cursor, dict)
                else str(oldest_cursor)
            )
        return await self._get_public_direct("/direct/inbox", login, extra)

    async def get_direct_requests(
        self,
        login: str,
        *,
        oldest_cursor: Any | None = None,
    ) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if oldest_cursor is not None:
            extra["oldest_cursor"] = (
                json.dumps(oldest_cursor, separators=(",", ":"))
                if isinstance(oldest_cursor, dict)
                else str(oldest_cursor)
            )
        return await self._get_public_direct("/direct/requests", login, extra)

    async def get_direct_thread(
        self,
        login: str,
        thread_id: str,
        *,
        oldest_cursor: Any | None = None,
    ) -> dict[str, Any]:
        extra: dict[str, Any] = {"thread_id": thread_id}
        if oldest_cursor is not None:
            extra["oldest_cursor"] = (
                json.dumps(oldest_cursor, separators=(",", ":"))
                if isinstance(oldest_cursor, dict)
                else str(oldest_cursor)
            )
        return await self._get_public_direct("/direct/thread", login, extra)

    def _web_headers(self) -> dict[str, str]:
        if not self._web_api_key or not self._web_cookie:
            raise BridgitAPIError("Bridgit web Direct is not configured", status_code=503)
        return {"Cookie": self._web_cookie}

    async def get_direct_web_inbox(self, login: str) -> dict[str, Any]:
        target_login = self._clean_login(login)
        headers = self._web_headers()
        data = await self._request(
            "POST",
            f"{self._web_origin}/api/direct/v3/web",
            payload={"api_key": self._web_api_key, "login": target_login},
            headers=headers,
            timeout=self._web_timeout,
        )
        return self._ensure_success(data)

    async def get_direct_web_thread(self, login: str, thread_id: str) -> dict[str, Any]:
        target_login = self._clean_login(login)
        headers = self._web_headers()
        data = await self._request(
            "GET",
            f"{self._web_origin}/api/direct/v3/thread",
            payload={
                "api_key": self._web_api_key,
                "login": target_login,
                "thread": thread_id,
            },
            headers=headers,
            timeout=self._web_timeout,
        )
        return self._ensure_success(data)
