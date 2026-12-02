"""The SAP client trusts a pinned self-signed certificate (also on Python 3.13+) and reports a bad file clearly."""

import datetime
import http.server
import json
import ssl
import threading

import pytest

from agents.verifier import VerifierMatchingAgent
from integrations.sap_odata import ODataConfig, ODataError, ODataSAPReader
from integrations.sap_odata import client as client_module
from integrations.sap_odata.client import ODataClient, build_verify, find_ca_bundle

BASE = "https://localhost:{port}/sap/opu/odata/sap"


def config(**env):
    values = {
        "SAP_ODATA_ENABLED": "true",
        "SAP_ODATA_BASE_URL": BASE.format(port=44300),
        "SAP_ODATA_CLIENT": "500",
        "SAP_ODATA_USER": "u",
        "SAP_ODATA_PASSWORD": "p",
        **env,
    }
    return ODataConfig.from_env(values)


def make_certificate(directory, name):
    """A self-signed certificate with no extensions (like SAP's) and its key, for host 'localhost'."""
    pytest.importorskip("cryptography")
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "TEST"),
            x509.NameAttribute(NameOID.COMMON_NAME, "localhost"),
        ]
    )
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = directory / f"{name}.pem", directory / f"{name}-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


@pytest.fixture()
def https_server(tmp_path):
    """A local HTTPS 'SAP' that answers every GET with one record; yields (port, certificate file)."""
    cert_path, key_path = make_certificate(tmp_path, "server")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"d": {"results": [{"ok": True}]}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_path, key_path)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1], cert_path
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def test_without_a_certificate_file_the_tls_setting_decides():
    assert build_verify(config(SAP_ODATA_VERIFY_TLS="true")) is True
    assert build_verify(config(SAP_ODATA_VERIFY_TLS="false")) is False


def test_missing_certificate_file_is_reported_clearly(tmp_path):
    missing = tmp_path / "missing.pem"
    with pytest.raises(ODataError) as error:
        ODataClient(config(SAP_ODATA_CA_BUNDLE=str(missing)))
    assert error.value.kind == ODataError.NOT_CONFIGURED
    assert "file not found" in str(error.value) and str(missing) in str(error.value)


def test_verifier_reports_a_missing_certificate_instead_of_a_vague_error(tmp_path):
    reader = ODataSAPReader(config(SAP_ODATA_CA_BUNDLE=str(tmp_path / "missing.pem")))
    result = VerifierMatchingAgent(sap_reader=reader).run({"po_number": "4200000001"})
    assert result["reason_codes"] == ["SAP_ODATA_NOT_CONFIGURED"]
    assert "file not found" in result["checks"]["po"]["details"]["error"]


def test_a_file_that_is_not_a_certificate_is_reported(tmp_path):
    bad = tmp_path / "bad.pem"
    bad.write_text("this is not a certificate", encoding="utf-8")
    with pytest.raises(ODataError) as error:
        ODataClient(config(SAP_ODATA_CA_BUNDLE=str(bad)))
    assert (
        error.value.kind == ODataError.NOT_CONFIGURED
        and "not a valid certificate" in str(error.value)
    )


def test_relative_path_is_found_from_the_current_folder(tmp_path, monkeypatch):
    cert_path, _ = make_certificate(tmp_path, "here")
    monkeypatch.chdir(tmp_path)
    assert find_ca_bundle("here.pem") == tmp_path / "here.pem"


def test_relative_path_is_also_found_from_the_agentic_ai_folder(tmp_path, monkeypatch):
    project, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    (project / "config").mkdir(parents=True)
    elsewhere.mkdir()
    cert_path, _ = make_certificate(project / "config", "sap-qa-ca")
    monkeypatch.setattr(client_module, "AGENTIC_AI_ROOT", project)
    monkeypatch.chdir(elsewhere)  # the service was started from another folder
    assert find_ca_bundle("config/sap-qa-ca.pem") == cert_path


def test_context_trusts_the_pinned_file_and_keeps_host_and_certificate_checks(
    tmp_path, monkeypatch
):
    cert_path, _ = make_certificate(tmp_path, "pinned")
    real = ssl.create_default_context

    def strict_by_default(*args, **kwargs):  # what Python 3.13 does
        context = real(*args, **kwargs)
        context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN | ssl.VERIFY_X509_STRICT
        return context

    monkeypatch.setattr(ssl, "create_default_context", strict_by_default)
    context = build_verify(config(SAP_ODATA_CA_BUNDLE=str(cert_path)))
    assert isinstance(context, ssl.SSLContext)
    assert (
        not context.verify_flags & ssl.VERIFY_X509_STRICT
    )  # the one check that is switched off
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True


def test_client_talks_to_an_https_server_with_a_pinned_self_signed_certificate(
    https_server,
):
    port, cert_path = https_server
    client = ODataClient(
        config(
            SAP_ODATA_BASE_URL=BASE.format(port=port),
            SAP_ODATA_CA_BUNDLE=str(cert_path),
        )
    )
    assert client.get("SERVICE", "EntitySet") == [{"ok": True}]


def test_a_different_certificate_is_still_refused(https_server, tmp_path):
    port, _ = https_server
    other_cert, _ = make_certificate(
        tmp_path, "other"
    )  # pinned, but not the one the server presents
    client = ODataClient(
        config(
            SAP_ODATA_BASE_URL=BASE.format(port=port),
            SAP_ODATA_CA_BUNDLE=str(other_cert),
        )
    )
    with pytest.raises(ODataError) as error:
        client.get("SERVICE", "EntitySet")
    assert error.value.kind == ODataError.UNREACHABLE
