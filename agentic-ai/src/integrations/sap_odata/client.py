"""Minimal read-only OData V2 client for SAP Gateway (HTTP Basic, JSON)."""
from __future__ import annotations

import logging
from typing import Any

import httpx

from .config import ODataConfig

logger = logging.getLogger("sap_odata")


class ODataError(Exception):
    """A failed SAP call. `kind` is stable and safe to show; the message never holds credentials."""

    UNREACHABLE = "SAP_UNREACHABLE"
    AUTH = "SAP_AUTH_FAILED"
    FORBIDDEN = "SAP_NOT_AUTHORIZED"
    NOT_FOUND = "SAP_SERVICE_NOT_FOUND"
    BAD_REQUEST = "SAP_REQUEST_REJECTED"
    SERVER = "SAP_SERVER_ERROR"
    NOT_CONFIGURED = "SAP_ODATA_NOT_CONFIGURED"
    BAD_RESPONSE = "SAP_RESPONSE_INVALID"

    def __init__(self, kind: str, message: str, *, status: int | None = None, transaction_id: str | None = None):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.transaction_id = transaction_id


def odata_quote(value: str) -> str:
    """Escape a value for use inside an OData string literal."""
    return str(value).replace("'", "''")


class ODataClient:
    def __init__(self, config: ODataConfig, *, transport: httpx.BaseTransport | None = None):
        missing = config.missing_settings()
        if missing:
            raise ODataError(ODataError.NOT_CONFIGURED, "Missing SAP OData settings: " + ", ".join(missing))
        self.config = config
        self._http = httpx.Client(
            auth=httpx.BasicAuth(config.user, config.password),
            timeout=config.timeout_seconds,
            verify=config.verify,
            transport=transport,
            headers={"Accept": "application/json"},
        )

    def close(self) -> None:
        self._http.close()

    def _url(self, service: str, path: str) -> str:
        return f"{self.config.base_url}/{service.strip('/')}/{path.lstrip('/')}"

    def get(self, service: str, path: str, params: dict[str, str] | None = None) -> list[dict[str, Any]]:
        """GET one entity set or entity. Returns a list of records (a single record becomes a 1-item list)."""
        query = {**(params or {}), "$format": "json", "sap-client": self.config.client}
        try:
            response = self._http.get(self._url(service, path), params=query)
        except httpx.TimeoutException as exc:
            raise ODataError(ODataError.UNREACHABLE, "SAP did not answer in time") from exc
        except httpx.HTTPError as exc:
            # Covers DNS failure (no VPN), refused connection and TLS trust errors.
            raise ODataError(ODataError.UNREACHABLE, f"SAP could not be reached: {type(exc).__name__}") from exc
        return self._parse(response)

    @staticmethod
    def _parse(response: httpx.Response) -> list[dict[str, Any]]:
        status = response.status_code
        if status == 200:
            try:
                body = response.json()
                data = body["d"]
            except (ValueError, KeyError, TypeError) as exc:
                raise ODataError(ODataError.BAD_RESPONSE, "SAP returned a body that is not OData JSON", status=status) from exc
            if isinstance(data, dict) and isinstance(data.get("results"), list):
                return data["results"]
            return [data] if isinstance(data, dict) else []
        message, transaction_id = _error_details(response)
        if status == 401:
            raise ODataError(ODataError.AUTH, "SAP rejected the user name or password", status=status)
        if status == 403:
            raise ODataError(ODataError.FORBIDDEN, "SAP user is not authorized for this service", status=status)
        if status == 404:
            raise ODataError(ODataError.NOT_FOUND, message or "Service or record not found", status=status,
                             transaction_id=transaction_id)
        if 400 <= status < 500:
            raise ODataError(ODataError.BAD_REQUEST, message or f"SAP rejected the request ({status})", status=status,
                             transaction_id=transaction_id)
        raise ODataError(ODataError.SERVER, message or f"SAP server error ({status})", status=status,
                         transaction_id=transaction_id)


def _error_details(response: httpx.Response) -> tuple[str, str | None]:
    try:
        error = response.json().get("error", {})
        message = (error.get("message") or {}).get("value") or ""
        transaction_id = (error.get("innererror") or {}).get("transactionid")
        return str(message), transaction_id
    except (ValueError, AttributeError):
        return "", None
