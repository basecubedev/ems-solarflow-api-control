# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Safe static asset lookup for the local dashboard servers, and the dashboard's addresses."""

import os


STATIC_CONTENT_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".woff2": "font/woff2",
}
DEFAULT_CONTENT_TYPE = "application/octet-stream"


def build_static_asset_index(static_dir):
    """Return request keys mapped to pre-resolved static files."""

    static_root = os.path.abspath(static_dir)
    assets = {}
    for root, dirs, files in os.walk(static_root):
        dirs[:] = [name for name in dirs if not name.startswith(".")]
        for filename in files:
            full_path = os.path.abspath(os.path.join(root, filename))
            relative_path = os.path.relpath(full_path, static_root)
            if relative_path.startswith(".."):
                continue
            key = relative_path.replace(os.sep, "/")
            _, extension = os.path.splitext(filename)
            content_type = STATIC_CONTENT_TYPES.get(
                extension.lower(), DEFAULT_CONTENT_TYPE
            )
            assets[key] = (full_path, content_type)
    return assets


def static_asset_key(request_path):
    """Normalize a request path into a static asset index key."""

    path = "/index.html" if request_path in ("", "/") else request_path
    if "\x00" in path:
        return None

    normalized = os.path.normpath(path.lstrip("/")).replace(os.sep, "/")
    if normalized in ("", ".", "..") or normalized.startswith("../"):
        return None
    return normalized


def lookup_static_asset(assets, request_path):
    """Resolve a request to an indexed asset, serving ``<dir>/index.html`` for a directory.

    The dashboard and the Admin console map their addresses onto the tree
    first, in :func:`modern_asset_path`.
    """

    key = static_asset_key(request_path)
    if key is None:
        return None
    asset = assets.get(key)
    if asset is not None:
        return asset
    return assets.get(f"{key}/index.html")


MODERN_DIR = "modern"
SHARED_ROOT_FILES = frozenset({"uPlot.min.css", "uPlot.iife.min.js", "uPlot.LICENSE"})


def modern_asset_path(request_path, shared=frozenset()):
    """The path inside the static tree that an address serves.

    The dashboard's and the Admin console's front end answers at the root from
    its build directory. ``shared`` names the files the page loads from the
    root of the tree instead -- the dashboard's uPlot (``SHARED_ROOT_FILES``),
    vendored once and hash-pinned in the licence inventory.
    """

    name = request_path.lstrip("/")
    if name in shared:
        return "/" + name
    return f"/{MODERN_DIR}/{name}"
