"""MODULES_DIR / RAD_MODULES provenance for run logs and HTML.

Public path policy (C1): prefer GROK_ROOT / STATS_ROOT / RAD_MODULES env and
project settings.ini; do not hard-code lab drive letters outside the documented
DEFAULT_GROK_ROOT lab exception in modules.config.paths (re-exported by
modules.console.paths for existing console scripts).

Redirecting the imported package via RAD_MODULES / MODULES_DIR is opt-in
(RAD_MODULES_ALLOW_OVERRIDE=1). Without that flag the env/ini values are
ignored so this checkout stays the sole runtime source.
"""
from __future__ import annotations

import configparser
import functools
import os
import subprocess
import warnings
from pathlib import Path
from typing import Any


@functools.lru_cache(maxsize=None)
def git_short_commit(root: Path) -> str:
    """Best-effort short SHA for *root* (empty when not a git work tree).

    Cached so import-time and repeated HTML/log calls do not spawn git again.
    """
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if out.returncode == 0:
            return (out.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _strict_from_env() -> bool:
    raw = (os.environ.get("RAD_MODULES_STRICT") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def override_allowed() -> bool:
    """True when RAD_MODULES / MODULES_DIR may redirect the imported package."""
    raw = (os.environ.get("RAD_MODULES_ALLOW_OVERRIDE") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _modules_dir_from_project(proj: str) -> tuple[str, Path] | None:
    """Read MODULES_DIR from the project's settings.ini, or None if unset.

    Expected I/O and parse errors are warned, not swallowed.
    """
    from modules.config.ini_io import read_ini, resolve_settings_ini

    try:
        ini = resolve_settings_ini(Path(proj))
        if not ini.is_file():
            return None
        raw = str(read_ini(ini).get("MODULES_DIR") or "").strip()
    except (OSError, ValueError, configparser.Error) as exc:
        warnings.warn(
            f"failed to read MODULES_DIR from project {proj}: {exc}",
            UserWarning,
            stacklevel=3,
        )
        return None
    if not raw:
        return None
    return (f"MODULES_DIR in {ini}", Path(raw))


def _configured_override_candidates() -> list[tuple[str, Path]]:
    cands: list[tuple[str, Path]] = []
    env = (os.environ.get("RAD_MODULES") or "").strip()
    if env:
        cands.append(("RAD_MODULES", Path(env)))
    proj = (os.environ.get("RAD_PROJECT") or "").strip()
    if proj:
        found = _modules_dir_from_project(proj)
        if found is not None:
            cands.append(found)
    return cands


def resolve_active_modules(
    package_dir: Path,
) -> tuple[str, Path, bool]:
    """Return (source_label, active_modules_dir, is_canonical).

    Canonical = the imported package directory (this checkout's modules/).
    RAD_MODULES / MODULES_DIR that resolve elsewhere are non-canonical, and
    only apply when RAD_MODULES_ALLOW_OVERRIDE is set.
    """
    here = package_dir.resolve()
    cands = _configured_override_candidates()
    if not override_allowed():
        ignored: list[str] = []
        for src, pth in cands:
            try:
                if pth.is_dir() and pth.resolve() != here:
                    ignored.append(f"{src}={pth}")
                elif not pth.is_dir():
                    ignored.append(f"{src}={pth} (missing)")
            except OSError as exc:
                warnings.warn(
                    f"failed to resolve {src}={pth}: {exc}",
                    UserWarning,
                    stacklevel=2,
                )
        if ignored:
            warnings.warn(
                "modules override ignored (set RAD_MODULES_ALLOW_OVERRIDE=1 to enable): "
                + "; ".join(ignored),
                UserWarning,
                stacklevel=2,
            )
        return "package", here, True
    for src, pth in cands:
        if not pth.is_dir():
            raise RuntimeError(f"{src} is not an existing directory: {pth}")
        resolved = pth.resolve()
        if resolved != here:
            return src, resolved, False
    return "package", here, True


def collect(
    package_dir: Path,
    *,
    version: str,
    include_commit: bool = True,
) -> dict[str, Any]:
    """Record code root + version + commit for the active modules tree.

    Pass include_commit=False at import time so importing modules does not
    spawn a git subprocess; emit_to_stdout / HTML generation fill it in.
    """
    source, active, canonical = resolve_active_modules(package_dir)
    code_root = active.parent if active.name.lower() == "modules" else active
    stats_env = (os.environ.get("STATS_ROOT") or "").strip()
    return {
        "source": source,
        "modules_dir": str(active),
        "code_root": str(code_root),
        "version": version,
        "commit": git_short_commit(code_root) if include_commit else "",
        "canonical": canonical,
        "stats_root_env": stats_env,
    }


def format_banner(rec: dict[str, Any]) -> str:
    commit = rec.get("commit") or "(no git)"
    flag = "canonical" if rec.get("canonical") else "NON-CANONICAL"
    lines = [
        "  modules provenance:",
        f"    source={rec.get('source')}  status={flag}",
        f"    modules_dir={rec.get('modules_dir')}",
        f"    code_root={rec.get('code_root')}",
        f"    version={rec.get('version')}  commit={commit}",
    ]
    if rec.get("stats_root_env"):
        lines.append(f"    STATS_ROOT={rec['stats_root_env']}")
    return "\n".join(lines)


def format_html_note(rec: dict[str, Any]) -> str:
    commit = rec.get("commit") or "no-git"
    flag = "canonical" if rec.get("canonical") else "NON-CANONICAL"
    return (
        '<p class="note" id="modules-provenance">'
        f"modules source={rec.get('source')} ({flag}); "
        f"version={rec.get('version')}; commit={commit}; "
        f"code_root={rec.get('code_root')}"
        "</p>"
    )


def enforce(rec: dict[str, Any], *, strict: bool | None = None) -> None:
    """Warn on non-canonical; raise when RAD_MODULES_STRICT is set."""
    if rec.get("canonical"):
        return
    msg = (
        f"modules loaded from non-canonical path {rec.get('modules_dir')} "
        f"(source={rec.get('source')}; version={rec.get('version')}; "
        f"commit={rec.get('commit') or 'no-git'}). "
        "Prefer this repo's modules/ as the sole SSOT; set RAD_MODULES_STRICT=1 "
        "to block non-canonical roots."
    )
    if strict is None:
        strict = _strict_from_env()
    if strict:
        raise RuntimeError(msg)
    warnings.warn(msg, UserWarning, stacklevel=3)


def emit_to_stdout(package_dir: Path, *, version: str) -> dict[str, Any]:
    """Collect, enforce, print banner; return the record (for HTML hook)."""
    rec = collect(package_dir, version=version, include_commit=True)
    enforce(rec)
    print(format_banner(rec), flush=True)
    return rec
