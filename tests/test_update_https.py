"""HTTPS i updateren: certifikat-fallback (U1) og krav om checksum (U2).

Netværket er mocket: urlopen udskiftes med en fake, der kaster en
certifikatfejl på de første forsøg, ligesom brugerens app.log viste det
("unable to get issuer certificate") ved hvert andet opstart.
"""

import hashlib
import io
import json
import ssl
import sys
import urllib.error
import zipfile

import pytest

import sangoptager.update as upd


def _cert_error() -> urllib.error.URLError:
    # Sådan pakker urllib en fejlet certifikatkontrol ind
    return urllib.error.URLError(ssl.SSLCertVerificationError(
        1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: "
           "unable to get issuer certificate (_ssl.c:1010)"))


class _Response(io.BytesIO):
    def __init__(self, data: bytes):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}


class _FakeNet:
    """Erstatning for urllib.request.urlopen.

    De første `cert_failures` kald fejler certifikatkontrollen; derefter
    svares der fra `routes` (url → bytes). Konteksten fra hvert kald gemmes,
    så testene kan se, at der aldrig blev kaldt uden certifikatkontrol.
    """

    def __init__(self, routes: dict[str, bytes], cert_failures: int = 1):
        self.routes = routes
        self.cert_failures = cert_failures
        self.calls: list[tuple[str, ssl.SSLContext | None]] = []

    def __call__(self, req, timeout=None, context=None):
        url = req.full_url if hasattr(req, "full_url") else req
        self.calls.append((url, context))
        if self.cert_failures > 0:
            self.cert_failures -= 1
            raise _cert_error()
        return _Response(self.routes[url])


def _assert_verifying(ctx):
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True


def _release_json(tag="v99.0.0", with_checksum=True) -> bytes:
    assets = [{"name": upd.ASSET_NAME, "size": 0,
               "browser_download_url": "https://dl/zip"}]
    if with_checksum:
        assets.append({"name": upd.CHECKSUM_NAME, "size": 90,
                       "browser_download_url": "https://dl/sha"})
    return json.dumps({"tag_name": tag, "assets": assets}).encode()


# ── U1: SSL-kontekst med fallback ───────────────────────────────────────────

@pytest.mark.parametrize("route", ["truststore", "certifi", "standard"])
def test_every_ssl_route_builds_a_verifying_context(route):
    """Ingen af vejene må slå certifikatkontrollen fra."""
    _assert_verifying(upd.build_ssl_context(route))


def test_ssl_routes_are_tried_in_the_agreed_order():
    assert [r[0] for r in upd._SSL_ROUTES] == ["truststore", "certifi",
                                               "standard"]


def test_check_retries_with_next_context_after_cert_error(monkeypatch, caplog):
    net = _FakeNet({upd.API_LATEST: _release_json()}, cert_failures=1)
    monkeypatch.setattr(upd.urllib.request, "urlopen", net)

    with caplog.at_level("INFO", logger=upd.log.name):
        info = upd.check_for_update(current="1.0.0")

    assert info is not None and info.tag == "v99.0.0"
    assert len(net.calls) == 2
    first, second = net.calls[0][1], net.calls[1][1]
    _assert_verifying(first)
    _assert_verifying(second)
    assert first is not second
    # Loggen skal sige, hvilken vej der virkede, når den første ikke gjorde
    assert "certifi" in caplog.text


def test_check_falls_through_to_python_default(monkeypatch):
    net = _FakeNet({upd.API_LATEST: _release_json()}, cert_failures=2)
    monkeypatch.setattr(upd.urllib.request, "urlopen", net)

    assert upd.check_for_update(current="1.0.0") is not None
    assert len(net.calls) == 3
    for _url, ctx in net.calls:
        _assert_verifying(ctx)


def test_check_raises_when_all_routes_fail_verification(monkeypatch):
    net = _FakeNet({upd.API_LATEST: _release_json()}, cert_failures=99)
    monkeypatch.setattr(upd.urllib.request, "urlopen", net)

    with pytest.raises(urllib.error.URLError) as excinfo:
        upd.check_for_update(current="1.0.0")
    assert isinstance(excinfo.value.reason, ssl.SSLCertVerificationError)
    assert len(net.calls) == 3


def test_other_network_errors_are_not_retried(monkeypatch):
    """Offline eller timeout skal ikke koste tre gange ventetiden."""
    calls = []

    def offline(req, timeout=None, context=None):
        calls.append(context)
        raise urllib.error.URLError(OSError("Netværket er nede"))

    monkeypatch.setattr(upd.urllib.request, "urlopen", offline)
    with pytest.raises(urllib.error.URLError):
        upd.check_for_update(current="1.0.0")
    assert len(calls) == 1


def test_http_errors_are_not_retried(monkeypatch):
    """Et svar fra serveren (fx 403 ved rate limit) er ikke en certifikatfejl."""
    calls = []

    def forbidden(req, timeout=None, context=None):
        calls.append(context)
        raise urllib.error.HTTPError(upd.API_LATEST, 403, "rate limit", {}, None)

    monkeypatch.setattr(upd.urllib.request, "urlopen", forbidden)
    with pytest.raises(urllib.error.HTTPError):
        upd.check_for_update(current="1.0.0")
    assert len(calls) == 1


@pytest.mark.parametrize("broken", [
    # TLS-fejl der ikke er en certifikatfejl
    urllib.error.URLError(ssl.SSLError(1, "[SSL] internal error")),
    # En fejl i selve vejen: truststore er aldrig kørt på brugerens Windows
    # inde i en PyInstaller-pakke, og en fejl dér må ikke lukke for alle
    # fremtidige opdateringer
    AttributeError("crypt32 mangler en funktion"),
    RuntimeError("uventet fejl i truststore"),
])
def test_a_broken_route_falls_through_to_the_next(monkeypatch, caplog, broken):
    calls = []

    def first_route_broken(req, timeout=None, context=None):
        calls.append(context)
        if len(calls) == 1:
            raise broken
        return _Response(_release_json())

    monkeypatch.setattr(upd.urllib.request, "urlopen", first_route_broken)
    with caplog.at_level("INFO", logger=upd.log.name):
        assert upd.check_for_update(current="1.0.0") is not None
    assert len(calls) == 2
    for ctx in calls:
        _assert_verifying(ctx)
    assert "certifi" in caplog.text


def test_missing_truststore_goes_straight_to_certifi(monkeypatch, caplog):
    # None i sys.modules får `import truststore` til at kaste ImportError
    monkeypatch.setitem(sys.modules, "truststore", None)
    net = _FakeNet({upd.API_LATEST: _release_json()}, cert_failures=0)
    monkeypatch.setattr(upd.urllib.request, "urlopen", net)

    with caplog.at_level("INFO", logger=upd.log.name):
        assert upd.check_for_update(current="1.0.0") is not None
    assert len(net.calls) == 1
    _assert_verifying(net.calls[0][1])
    assert "certifi" in caplog.text


# ── Download (U1 + U2) ──────────────────────────────────────────────────────

def _zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Sangoptager/Sangoptager.exe", b"exe 99")
        zf.writestr("Sangoptager/_internal/qt.dll", b"dll 99")
    return buf.getvalue()


def _run_download(info, monkeypatch, tmp_path, net):
    monkeypatch.setattr(upd.urllib.request, "urlopen", net)
    monkeypatch.setattr(upd.tempfile, "gettempdir", lambda: str(tmp_path))
    worker = upd.UpdateDownloadWorker(info)
    result = {"ready": None, "failed": None}
    worker.ready.connect(lambda new_dir, tmp: result.__setitem__("ready", new_dir))
    worker.failed.connect(lambda msg: result.__setitem__("failed", msg))
    worker.run()            # direkte i testens tråd, så signalerne når frem
    return result


def test_download_retries_with_next_context_after_cert_error(
        monkeypatch, tmp_path):
    data = _zip_bytes()
    digest = hashlib.sha256(data).hexdigest()
    net = _FakeNet({"https://dl/zip": data,
                    "https://dl/sha": f"{digest}  {upd.ASSET_NAME}".encode()},
                   cert_failures=1)
    info = upd.UpdateInfo(tag="v99.0.0", url="https://dl/zip", size=len(data),
                          sha256_url="https://dl/sha")

    result = _run_download(info, monkeypatch, tmp_path, net)

    assert result["failed"] is None
    assert result["ready"] is not None
    urls = [u for u, _ctx in net.calls]
    assert urls == ["https://dl/zip", "https://dl/zip", "https://dl/sha"]
    for _url, ctx in net.calls:
        _assert_verifying(ctx)


def test_download_without_checksum_is_refused(monkeypatch, tmp_path):
    """U2: uden .sha256 på releaset installeres der ikke."""
    net = _FakeNet({"https://dl/zip": _zip_bytes()}, cert_failures=0)
    info = upd.UpdateInfo(tag="v99.0.0", url="https://dl/zip", size=0,
                          sha256_url=None)

    result = _run_download(info, monkeypatch, tmp_path, net)

    assert result["ready"] is None
    assert result["failed"] and "checksum" in result["failed"].lower()
    # Afvises før de ~200 MB hentes
    assert net.calls == []
