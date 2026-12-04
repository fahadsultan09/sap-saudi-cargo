"""Minimal read-only OData V2 client for SAP Gateway (HTTP Basic, JSON)."""

from __future__ import annotations

import logging
import ssl
from pathlib import Path
from typing import Any

import httpx

from .config import ODataConfig

logger = logging.getLogger("sap_odata")

AGENTIC_AI_ROOT = Path(__file__).resolve().parents[3]  # the agentic-ai folder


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

    def __init__(
        self,
        kind: str,
        message: str,
        *,
        status: int | None = None,
        transaction_id: str | None = None,
    ):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.transaction_id = transaction_id


def odata_quote(value: str) -> str:
    """Escape a value for use inside an OData string literal."""
    return str(value).replace("'", "''")


def find_ca_bundle(path: str) -> Path:
    """The certificate file: as given (relative to the current folder), else relative to the agentic-ai folder."""
    given = Path(path).expanduser()
    for candidate in (
        [given]
        if given.is_absolute()
        else [Path.cwd() / given, AGENTIC_AI_ROOT / given]
    ):
        if candidate.is_file():
            return candidate
    raise ODataError(
        ODataError.NOT_CONFIGURED, f"SAP_ODATA_CA_BUNDLE file not found: {path}"
    )


def build_verify(config: ODataConfig) -> bool | ssl.SSLContext:
    """How httpx checks SAP's certificate: the pinned certificate file if one is configured, else the TLS setting."""
    if not config.ca_bundle:
        return config.verify_tls
    bundle = find_ca_bundle(config.ca_bundle)
    try:
        context = ssl.create_default_context(cafile=str(bundle))
    except (ssl.SSLError, OSError) as exc:
        raise ODataError(
            ODataError.NOT_CONFIGURED,
            f"SAP_ODATA_CA_BUNDLE is not a valid certificate file: {bundle}",
        ) from exc
    # Python 3.13+ verifies strictly by default and refuses a trusted certificate that is not marked as a CA;
    # SAP's self-signed certificate has no extensions at all. Only that one check is switched off: the server
    # must still present exactly this certificate, and its host name and expiry date are still checked.
    context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return context


class ODataClient:
    def __init__(
        self, config: ODataConfig, *, transport: httpx.BaseTransport | None = None
    ):
        missing = config.missing_settings()
        if missing:
            raise ODataError(
                ODataError.NOT_CONFIGURED,
                "Missing SAP OData settings: " + ", ".join(missing),
            )
        self.config = config
        self._http = httpx.Client(
            auth=httpx.BasicAuth(config.user, config.password),
            timeout=config.timeout_seconds,
            verify=build_verify(config),
            transport=transport,
            headers={"Accept": "application/json"},
        )

    def close(self) -> None:
        self._http.close()

    def _url(self, service: str, path: str) -> str:
        return f"{self.config.base_url}/{service.strip('/')}/{path.lstrip('/')}"

    def get(
        self, service: str, path: str, params: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        """GET one entity set or entity. Returns a list of records (a single record becomes a 1-item list)."""
        query = {**(params or {}), "$format": "json", "sap-client": self.config.client}
        try:
            response = self._http.get(self._url(service, path), params=query)
        except httpx.TimeoutException as exc:
            raise ODataError(
                ODataError.UNREACHABLE, "SAP did not answer in time"
            ) from exc
        except httpx.HTTPError as exc:
            # Covers DNS failure (no VPN), refused connection and TLS trust errors.
            raise ODataError(
                ODataError.UNREACHABLE,
                f"SAP could not be reached: {type(exc).__name__}",
            ) from exc
        return self._parse(response)

    @staticmethod
    def _parse(response: httpx.Response) -> list[dict[str, Any]]:
        status = response.status_code
        if status == 200:
            try:
                body = response.json()
                data = body["d"]
            except (ValueError, KeyError, TypeError) as exc:
                raise ODataError(
                    ODataError.BAD_RESPONSE,
                    "SAP returned a body that is not OData JSON",
                    status=status,
                ) from exc
            if isinstance(data, dict) and isinstance(data.get("results"), list):
                return data["results"]
            return [data] if isinstance(data, dict) else []
        message, transaction_id = _error_details(response)
        if status == 401:
            raise ODataError(
                ODataError.AUTH, "SAP rejected the user name or password", status=status
            )
        if status == 403:
            raise ODataError(
                ODataError.FORBIDDEN,
                "SAP user is not authorized for this service",
                status=status,
            )
        if status == 404:
            raise ODataError(
                ODataError.NOT_FOUND,
                message or "Service or record not found",
                status=status,
                transaction_id=transaction_id,
            )
        if 400 <= status < 500:
            raise ODataError(
                ODataError.BAD_REQUEST,
                message or f"SAP rejected the request ({status})",
                status=status,
                transaction_id=transaction_id,
            )
        raise ODataError(
            ODataError.SERVER,
            message or f"SAP server error ({status})",
            status=status,
            transaction_id=transaction_id,
        )


def _error_details(response: httpx.Response) -> tuple[str, str | None]:
    try:
        error = response.json().get("error", {})
        message = (error.get("message") or {}).get("value") or ""
        transaction_id = (error.get("innererror") or {}).get("transactionid")
        return str(message), transaction_id
    except (ValueError, AttributeError):
        return "", None
