"""HTTPS helper shared by the scripts that call Auth0 directly (smoke.py, adopt.py).

Some Python installs (notably the python.org macOS build) ship WITHOUT a CA bundle, so every HTTPS call fails with
CERTIFICATE_VERIFY_FAILED even though curl and browsers work. This module uses the normal verification and, only when
Python has no CA certificates at all, falls back to the operating system's bundle. Verification is never disabled.
To force a specific bundle (e.g. a corporate proxy CA), set SSL_CERT_FILE=/path/to/bundle.pem.
"""
import os, ssl, urllib.request

FALLBACK_BUNDLES = (
    "/etc/ssl/cert.pem",                         # macOS, many BSDs
    "/etc/ssl/certs/ca-certificates.crt",        # Debian/Ubuntu
    "/etc/pki/tls/certs/ca-bundle.crt",          # RHEL/Fedora
    "/opt/homebrew/etc/ca-certificates/cert.pem",
    "/usr/local/etc/openssl@3/cert.pem",
)


def ssl_context():
    explicit = os.environ.get("SSL_CERT_FILE")
    if explicit and os.path.exists(explicit):
        return ssl.create_default_context(cafile=explicit)
    ctx = ssl.create_default_context()
    if ctx.cert_store_stats().get("x509_ca", 0) == 0:       # Python found no CA certificates
        for path in FALLBACK_BUNDLES:
            if os.path.exists(path):
                return ssl.create_default_context(cafile=path)
    return ctx


def urlopen(req, timeout=30):
    return urllib.request.urlopen(req, timeout=timeout, context=ssl_context())
