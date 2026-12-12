#!/usr/bin/env python3
"""Check the optional Octopus Spain website login and cookie-based GraphQL proxy."""

from __future__ import annotations

from typing import Any

import aiohttp

if __package__:
    from . import smoke_test_api as smoke
else:
    import smoke_test_api as smoke

LOGIN_ENDPOINT = "https://octopusenergy.es/api/auth/login"
GRAPHQL_PROXY_ENDPOINT = "https://octopusenergy.es/api/graphql/kraken"


async def _web_post(
    session: aiohttp.ClientSession, endpoint: str, payload: dict[str, Any], referrer: str
) -> dict[str, Any]:
    """Reject redirects and never pass through response bodies or server messages."""

    headers = {
        "origin": "https://octopusenergy.es",
        "referer": f"https://octopusenergy.es/{referrer}",
        "user-agent": "Mozilla/5.0 HomeAssistant-OctopusSpain-SmokeTest",
    }
    async with session.post(
        endpoint, json=payload, headers=headers, allow_redirects=False, timeout=30
    ) as response:
        if response.status == 401:
            raise smoke.api.OctopusSpainAuthError
        if response.status == 403:
            raise smoke.api.OctopusSpainPermissionError
        if response.status == 429:
            raise smoke.api.OctopusSpainRateLimitError
        if response.status >= 500:
            raise smoke.api.OctopusSpainTemporaryError
        if not 200 <= response.status < 300:
            raise smoke.api.OctopusSpainError
        data = await response.json(content_type=None)
    if data is None and endpoint == LOGIN_ENDPOINT:
        return {}
    if not isinstance(data, dict):
        raise smoke.api.OctopusSpainError
    return data


class WebClient(smoke.api.OctopusSpainClient):
    """Run the same domain queries as the integration through the website session."""

    async def async_login(self, *, force_password: bool = False) -> None:
        payload = {"email": self._email, "password": self._password, "nextPage": "/dashboard"}
        data = await _web_post(self.session, LOGIN_ENDPOINT, payload, "login")
        if data.get("error") or data.get("errors") or data.get("success") is False:
            raise smoke.SmokeError("web_login_failed")
        if not self.session.cookie_jar:
            raise smoke.SmokeError("web_session_missing")
        print("session_cookies: present")

    async def async_graphql(
        self, operation_name: str, query: str, variables: dict[str, Any]
    ) -> dict[str, Any]:
        payload = {"operationName": operation_name, "query": query, "variables": variables}
        data = await _web_post(self.session, GRAPHQL_PROXY_ENDPOINT, payload, "dashboard")
        return self._handle_graphql_response(operation_name, data)


async def main() -> int:
    return await smoke.run(smoke.smoke_test, WebClient)


if __name__ == "__main__":
    smoke.cli(__doc__, main)
