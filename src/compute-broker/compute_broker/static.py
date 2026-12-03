"""Serves the dashboard's files from web/ at `/`. Only GET, only known extensions, no path escape.
The page and service worker carry a content hash of the shell, so a restart after an edit ships
the new version without a manual bump."""

import hashlib
import os

from .web import Raw

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml",
         ".webmanifest": "application/manifest+json"}
TOP = ("sw.js", "manifest.webmanifest")
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'")


_VERSIONS = {}


def shell_version(root=WEB):
    """Short hash over every css/js/html file (computed once per process): cache name and ?v=."""
    if root not in _VERSIONS:
        _VERSIONS[root] = _hash_shell(root)
    return _VERSIONS[root]


def _hash_shell(root):
    h = hashlib.sha256()
    for base, _, files in sorted(os.walk(root)):
        for name in sorted(files):
            if name.endswith((".js", ".css", ".html", ".webmanifest")):
                with open(os.path.join(base, name), "rb") as fh:
                    h.update(name.encode() + fh.read())
    return h.hexdigest()[:10]


def _file(rel, root):
    path = os.path.realpath(os.path.join(root, rel))
    if not path.startswith(os.path.realpath(root) + os.sep) or not os.path.isfile(path):
        return None
    ext = os.path.splitext(path)[1]
    if ext not in TYPES:
        return None
    with open(path, "rb") as fh:
        return path, ext, fh.read()


def reply(parts, root=WEB, version=None):
    """(200, Raw) for a dashboard file, or None when `parts` is not one of ours."""
    if parts and parts[0] not in ("css", "js", "icons") and parts[0] not in TOP:
        return None
    rel = "/".join(parts) if parts else "index.html"
    got = _file(rel, root)
    if got is None:
        return None
    _, ext, data = got
    ver = version or shell_version(root)
    if rel in ("index.html", "sw.js"):
        data = data.replace(b"__V__", ver.encode())
    head = {"Cache-Control": "no-cache"}
    if rel == "index.html":
        head["Content-Security-Policy"] = CSP
    if rel == "sw.js":
        head["Service-Worker-Allowed"] = "/"
    return 200, Raw(TYPES[ext], data, head)


def route(app, method, parts, query, body, now):
    """Broker route callable: GET /, /css/*, /js/*, /icons/*, /sw.js, /manifest.webmanifest."""
    if method != "GET":
        return None
    return reply(parts, getattr(app, "web_root", WEB))
