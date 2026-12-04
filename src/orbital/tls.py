"""Trusted CA certificates (issue #386, docs/ADMIN.md "Trusted CA certificates").

The admin's extra CAs (Settings.trusted_ca_file, the chart's trustedCA
ConfigMap) are added to the usual public roots, never used in their place:
the trust bundle is certifi's Mozilla roots followed by the extra CAs.

- the control plane's own HTTPS calls (OIDC, oauth2-proxy, Prometheus) verify
  with httpx_verify(), and its `git ls-remote` with GIT_SSL_CAINFO pointing at
  bundle_file();
- build, scan and app pods get bundle() through a ConfigMap the control plane
  writes into their namespace (k8s/builder.py, k8s/scanner.py,
  k8s/resources.py); app pods only when Settings.trusted_ca_apps is set.

With no extra CA configured every function here leaves things as they were:
httpx_verify() is True (httpx's default, certifi), bundle() is "".
"""

import hashlib
import os
import ssl
import tempfile
from functools import lru_cache

import certifi
from cryptography import x509

# the ConfigMap that carries the bundle into the scans and apps namespaces
# (the builds namespace has it in its support ConfigMap), and its key
CONFIGMAP = "orbital-trusted-ca"
CONFIGMAP_KEY = "ca.crt"
# where pods mount it (app and scan pods; build pods read it from /scripts)
MOUNT_DIR = "/etc/orbital/trusted-ca"
MOUNT_PATH = f"{MOUNT_DIR}/{CONFIGMAP_KEY}"


class TrustedCAError(ValueError):
    pass


def load_pem(path: str) -> str:
    """The PEM text of the CA certificates in `path`, checked: at least one
    certificate, and nothing that doesn't parse."""
    try:
        with open(path, encoding="ascii") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise TrustedCAError(f"cannot read {path}: {e}") from e
    try:
        certs = x509.load_pem_x509_certificates(text.encode())
    except ValueError as e:
        raise TrustedCAError(f"{path} is not a list of PEM certificates: {e}") from e
    if not certs:  # pragma: no cover - load_pem_x509_certificates raises on none
        raise TrustedCAError(f"{path} holds no certificate")
    return text.strip() + "\n"


@lru_cache(maxsize=4)
def _bundle(extra_pem: str) -> str:
    with open(certifi.where(), encoding="ascii") as f:
        roots = f.read()
    return roots.rstrip("\n") + "\n\n# Orbital: trusted CA certificates\n" + extra_pem


def bundle(extra_pem: str) -> str:
    """The trust bundle: the public roots, then the extra CAs. "" without any."""
    return _bundle(extra_pem) if extra_pem else ""


@lru_cache(maxsize=4)
def _ssl_context(extra_pem: str) -> ssl.SSLContext:
    context = ssl.create_default_context(cafile=certifi.where())
    context.load_verify_locations(cadata=extra_pem)
    return context


def ssl_context(extra_pem: str) -> ssl.SSLContext | None:
    """An SSL context trusting the public roots and the extra CAs; None
    without any (the library's default then applies)."""
    return _ssl_context(extra_pem) if extra_pem else None


def httpx_verify(extra_pem: str) -> ssl.SSLContext | bool:
    """httpx's `verify` for the control plane's own HTTPS calls."""
    return _ssl_context(extra_pem) if extra_pem else True


@lru_cache(maxsize=4)
def _bundle_file(extra_pem: str) -> str:
    content = bundle(extra_pem)
    digest = hashlib.sha256(content.encode()).hexdigest()[:16]
    path = os.path.join(tempfile.gettempdir(), f"orbital-ca-bundle-{digest}.crt")
    fd, tmp = tempfile.mkstemp(dir=tempfile.gettempdir(), prefix="orbital-ca-")
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(content)
    os.chmod(tmp, 0o444)
    os.replace(tmp, path)
    return path


def git_env(extra_pem: str) -> dict[str, str]:
    """Environment for a git command run by the control plane: the bundle
    as git's CA file (git's own default otherwise)."""
    return {"GIT_SSL_CAINFO": _bundle_file(extra_pem)} if extra_pem else {}
