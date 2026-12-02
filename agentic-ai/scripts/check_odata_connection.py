"""Time each stage of the connection to the SAP OData host, to see where it stalls or fails (read-only).

Usage (VPN on, SAP_ODATA_* set in config/.env), from the agentic-ai folder:
  python scripts/check_odata_connection.py

Stages: DNS -> TCP connect -> TLS handshake (with the CA bundle from .env) -> one GET of a service document.
The password is never printed.
"""

from __future__ import annotations

import hashlib
import socket
import ssl
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import httpx  # noqa: E402

from api import config as _config  # noqa: F401,E402  (loads config/.env)
from integrations.sap_odata import ODataConfig  # noqa: E402
from integrations.sap_odata.client import (
    ODataError,
    build_verify,
    find_ca_bundle,
)  # noqa: E402


def fingerprint(der: bytes) -> str:
    return ":".join(f"{b:02X}" for b in hashlib.sha256(der).digest())


def stage(name: str, fn):
    started = time.perf_counter()
    try:
        result = fn()
        print(f"[ OK ] {name:<12} {time.perf_counter() - started:6.2f}s")
        return True, result
    except (
        Exception
    ) as exc:  # noqa: BLE001 - this is a diagnostic: show whatever went wrong
        print(
            f"[FAIL] {name:<12} {time.perf_counter() - started:6.2f}s  {type(exc).__name__}: {exc}"
        )
        return False, None


def main() -> int:
    cfg = ODataConfig.from_env()
    missing = cfg.missing_settings()
    if not cfg.enabled or missing:
        print(
            "SAP_ODATA is not ready:",
            "set SAP_ODATA_ENABLED=true" if not cfg.enabled else "",
            ", ".join(missing),
        )
        return 2
    url = urlparse(cfg.base_url)
    host, port = url.hostname, url.port or 443
    bundle, bundle_note = None, "(none: system trust store)"
    if cfg.ca_bundle:
        try:
            bundle = find_ca_bundle(cfg.ca_bundle)
            bundle_note = f"{bundle}  [file found]"
        except ODataError:
            bundle_note = f"{cfg.ca_bundle}  [FILE NOT FOUND]"
    print(
        f"Host {host}:{port} | client {cfg.client} | user {cfg.user} | timeout setting {cfg.timeout_seconds:g}s"
    )
    print(f"CA bundle: {bundle_note}")
    print()

    ok, infos = stage(
        "DNS", lambda: socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    )
    if not ok:
        print("-> The host name does not resolve: connect the VPN / check DNS.")
        return 1
    ip = infos[0][4][0]
    print(f"       resolves to {ip}")

    ok, sock = stage(
        "TCP connect", lambda: socket.create_connection((ip, port), timeout=15)
    )
    if not ok:
        print(
            "-> The port does not open: the VPN does not route to this host, or a firewall blocks it."
        )
        return 1

    def handshake():
        verify = build_verify(cfg)  # exactly what the app uses
        context = (
            verify
            if isinstance(verify, ssl.SSLContext)
            else (
                ssl.create_default_context()
                if verify
                else ssl._create_unverified_context()
            )
        )
        with context.wrap_socket(sock, server_hostname=host) as tls:
            return tls.getpeercert(binary_form=True)

    ok, der = stage("TLS", handshake)
    if ok:
        print(f"       server certificate SHA-256 {fingerprint(der)}")
        if bundle:
            pem_der = ssl.PEM_cert_to_DER_cert(bundle.read_text())
            print(
                "       CA bundle certificate  "
                + (
                    "matches the server"
                    if pem_der == der
                    else "DIFFERS from the server"
                )
            )
    else:
        sock.close()
        print(
            "-> The secure handshake failed: check SAP_ODATA_CA_BUNDLE (right file, right system: QA vs DEV)."
        )
        return 1

    service = f"{cfg.base_url}/{cfg.po_lines_service}/"
    started = time.perf_counter()
    try:
        response = httpx.get(
            service,
            params={"sap-client": cfg.client, "$format": "json"},
            auth=(cfg.user, cfg.password),
            verify=cfg.verify,
            timeout=60,
            headers={"Accept": "application/json"},
        )
        took = time.perf_counter() - started
        print(f"[ OK ] {'HTTP GET':<12} {took:6.2f}s  status {response.status_code}")
        hint = {
            200: "everything works.",
            401: "SAP rejected the user name or password.",
            403: "the user is not authorized for this service.",
            404: "service or client not found (host/client/service name).",
        }
        print(
            "->",
            hint.get(
                response.status_code,
                f"unexpected answer from SAP ({response.status_code}).",
            ),
        )
        if response.status_code == 200 and took > cfg.timeout_seconds:
            print(
                f"-> NOTE: SAP took {took:.0f}s, longer than SAP_ODATA_TIMEOUT_SECONDS={cfg.timeout_seconds:g}. "
                "Raise that setting (for example to 60)."
            )
        return 0 if response.status_code == 200 else 1
    except httpx.TimeoutException:
        print(
            f"[FAIL] {'HTTP GET':<12} {time.perf_counter() - started:6.2f}s  no answer within 60s"
        )
        print(
            "-> The connection is fine but SAP does not answer: ask the SAP team whether the Gateway service is up for this user."
        )
        return 1
    except Exception as exc:  # noqa: BLE001
        print(
            f"[FAIL] {'HTTP GET':<12} {time.perf_counter() - started:6.2f}s  {type(exc).__name__}: {exc}"
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
