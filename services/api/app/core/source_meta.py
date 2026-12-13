from __future__ import annotations

import hashlib
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from mosp.security.regex import scan_pattern

from app.core.config import settings
from app.core.managed_configuration import load_documents
from app.db import session as db_session
from app.db.models import IntegrationCollector
from app.ingest import registry


@dataclass(frozen=True)
class SourceMeta:
    """UI-facing display metadata for an event source."""

    source: str
    label: str
    color: str  # normalized hex: #RRGGBB


_HEX_RE = scan_pattern(r"^#?[0-9a-fA-F]{6}$")
_HEX3_RE = scan_pattern(r"^#?[0-9a-fA-F]{3}$")
_ENV_PREFIX_NAME = "KEEN_SOURCE_NAME_"
_ENV_PREFIX_COLOR = "KEEN_SOURCE_COLOR_"


def _normalize_hex_color(raw: str | None) -> str | None:
    s = (raw or "").strip()
    if not s:
        return None
    if _HEX3_RE.match(s):
        s = s[1:] if s.startswith("#") else s
        s = "#" + "".join(ch * 2 for ch in s)
        return s.upper()
    if _HEX_RE.match(s):
        if not s.startswith("#"):
            s = "#" + s
        return s.upper()
    return None


def normalize_hex_color(raw: str | None) -> str | None:
    """Normalize a hex color string to '#RRGGBB' (upper-case).

    Accepts '#RGB', 'RGB', '#RRGGBB', or 'RRGGBB'. Returns None if invalid.
    """
    return _normalize_hex_color(raw)


SOURCE_LABELS = {
    "imap": "IMAP mail",
    "rss": "RSS",
    "github": "GitHub",
    "gitlab": "GitLab",
    "forgejo": "Forgejo",
    "gitea": "Gitea",
    "elasticsearch": "Elasticsearch",
    "loki": "Loki",
    "jenkins": "Jenkins",
    "redmine": "Redmine",
    "riskledger": "Risk Ledger",
    "op_events": "1Password",
    "bitwarden": "Bitwarden",
    "mosyle": "Mosyle",
    "cloudflare": "Cloudflare",
    "bookstack": "BookStack",
    "taiga": "Taiga",
    "google_workspace": "Google Workspace",
    "cloudwatch_logs": "AWS CloudWatch Logs",
    "aws": "AWS",
    "azure": "Microsoft Entra ID and Azure",
    "google_cloud": "Google Cloud",
    "linode": "Akamai Cloud (Linode)",
    "digitalocean": "DigitalOcean",
    "scaleway": "Scaleway",
    "keen-agent": "Keen Agent",
    "webhooks": "Webhooks",
    "diary": "Diary",
}


def _humanize_source(source: str) -> str:
    if source in SOURCE_LABELS:
        return SOURCE_LABELS[source]
    # Keep colon semantics readable (e.g. webhook:something -> Webhook: Something)
    parts = [p for p in scan_pattern(r"(:)").split(source) if p != ""]
    out: list[str] = []
    for p in parts:
        if p == ":":
            out.append(":")
            continue
        # replace separators with spaces and Title Case
        s = scan_pattern(r"[_-]+").sub(" ", p).strip()
        out.append(s[:1].upper() + s[1:])
    # Ensure spacing around colons is pretty
    joined = " ".join(out).replace(" : ", ": ").replace(" :", ":")
    return joined.strip() or source


def _hsl_to_rgb(h: float, s: float, light: float) -> tuple[int, int, int]:
    # h: 0-360, s/light: 0-1
    c = (1 - abs(2 * light - 1)) * s
    x = c * (1 - abs(((h / 60) % 2) - 1))
    m = light - c / 2
    if 0 <= h < 60:
        r1, g1, b1 = c, x, 0.0
    elif 60 <= h < 120:
        r1, g1, b1 = x, c, 0.0
    elif 120 <= h < 180:
        r1, g1, b1 = 0.0, c, x
    elif 180 <= h < 240:
        r1, g1, b1 = 0.0, x, c
    elif 240 <= h < 300:
        r1, g1, b1 = x, 0.0, c
    else:
        r1, g1, b1 = c, 0.0, x
    r = int(round((r1 + m) * 255))
    g = int(round((g1 + m) * 255))
    b = int(round((b1 + m) * 255))
    return max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b))


def _auto_color(source: str) -> str:
    # Deterministic but pleasant colors.
    digest = hashlib.sha1(source.encode("utf-8"), usedforsecurity=False)
    h = int(digest.hexdigest()[:8], 16) % 360
    # tuned for readable text with a light background tint in the UI
    r, g, b = _hsl_to_rgb(float(h), 0.62, 0.42)
    return f"#{r:02X}{g:02X}{b:02X}"


def _env_key(source: str) -> str:
    # SOURCE_NAME_<KEY> where <KEY> is upper and non-alnum -> underscore.
    return scan_pattern(r"[^A-Za-z0-9]").sub("_", source).upper()


def _merge(
    meta: dict[str, dict[str, str]],
    source: str,
    *,
    label: str | None,
    color: str | None,
) -> None:
    cur = meta.get(source) or {}
    if label:
        cur["label"] = label
    if color:
        cur["color"] = color
    if cur:
        meta[source] = cur


def _load_source_meta() -> dict[str, dict[str, str]]:
    """Load configured source meta from YAML configs + env overrides."""

    meta: dict[str, dict[str, str]] = {
        "keen-agent": {"label": "Keen Agent", "color": "#6935BE"}
    }

    # Plugin configs (poll + other ingestion providers)
    plugin_cfgs: dict[str, str] = {
        source.name: source.config_path for source in registry.polled()
    }

    # One session reads every document, the webhooks included.
    documents = load_documents({**plugin_cfgs, "webhooks": settings.webhooks_path})
    for src in plugin_cfgs:
        cfg = documents[src]
        label = (cfg.get("ui_name") or cfg.get("display_name") or "").strip() or None
        color = _normalize_hex_color(cfg.get("ui_color") or cfg.get("badge_color"))
        _merge(meta, src, label=label, color=color)

    # Webhooks: providers -> webhook:<provider>
    wcfg = documents["webhooks"]
    providers = wcfg.get("providers") or {}
    if isinstance(providers, dict):
        for prov, pcfg in providers.items():
            if not isinstance(pcfg, dict):
                continue
            src = f"webhook:{prov}"
            label = (
                pcfg.get("ui_name") or pcfg.get("display_name") or ""
            ).strip() or None
            color = _normalize_hex_color(
                pcfg.get("ui_color") or pcfg.get("badge_color")
            )
            _merge(meta, src, label=label, color=color)

    # Generic collectors retain stable source IDs while showing their editable names.
    try:
        with db_session.SessionLocal() as db:
            for collector in db.query(IntegrationCollector).all():
                _merge(
                    meta,
                    "integration:" + collector.id,
                    label=collector.name,
                    color="#6935BE",
                )
    except Exception:
        # Metadata must remain available during a rolling database upgrade.
        pass

    # Env overrides (highest priority)
    # - KEEN_SOURCE_NAME_TAIGA=Tracker
    # - KEEN_SOURCE_COLOR_TAIGA=#FF00AA
    env = os.environ
    # Build a lookup for all env keys we find.
    name_by_key: dict[str, str] = {}
    color_by_key: dict[str, str] = {}
    for k, v in env.items():
        if k.startswith(_ENV_PREFIX_NAME):
            key = k[len(_ENV_PREFIX_NAME) :].strip().upper()
            if key and v.strip():
                name_by_key[key] = v.strip()
        elif k.startswith(_ENV_PREFIX_COLOR):
            key = k[len(_ENV_PREFIX_COLOR) :].strip().upper()
            c = _normalize_hex_color(v)
            if key and c:
                color_by_key[key] = c

    # Apply env overrides for any known configured sources
    known_sources = set(meta.keys())
    for src in list(known_sources):
        key = _env_key(src)
        _merge(meta, src, label=name_by_key.get(key), color=color_by_key.get(key))

    # Also allow env overrides for sources not in config (e.g. diary)
    for k in set(name_by_key.keys()) | set(color_by_key.keys()):
        # We cannot reliably reverse the env key to a source string, so we only
        # support env overrides for non-config sources via explicit key match on
        # the raw source (e.g. SOURCE_NAME_DIARY for source="diary").
        # This is handled at lookup time.
        pass

    return meta


class _Refreshed:
    """The configured source meta, loaded once for each refresh bucket.

    Loading opens database sessions of its own while the caller's request
    session holds a pooled connection. One thread loads a new bucket while the
    others keep reading the previous one, so requests arriving together as a
    bucket starts take no more connections than one load. Before the first
    load there is nothing to read, and the others wait for it.
    """

    def __init__(self, load: Callable[[], dict[str, dict[str, str]]]) -> None:
        self._load = load
        self._lock = threading.Lock()
        self._held: tuple[int, dict[str, dict[str, str]]] | None = None

    def __call__(self, refresh_bucket: int) -> dict[str, dict[str, str]]:
        held = self._held
        if held is not None:
            if held[0] == refresh_bucket:
                return held[1]
            if not self._lock.acquire(blocking=False):
                return held[1]
        else:
            self._lock.acquire()
        try:
            held = self._held
            if held is None or held[0] != refresh_bucket:
                held = (refresh_bucket, self._load())
                self._held = held
            return held[1]
        finally:
            self._lock.release()

    def cache_clear(self) -> None:
        with self._lock:
            self._held = None


_configured_source_meta = _Refreshed(_load_source_meta)


def get_source_meta(source: str) -> SourceMeta:
    """Return UI display metadata for a source.

    Priority:
      1) Env overrides (KEEN_SOURCE_NAME_*/KEEN_SOURCE_COLOR_*) for this source
      2) YAML config (ui_name/ui_color) for this source
      3) Generated defaults (humanized label + deterministic color)
    """

    src = (source or "").strip() or "unknown"
    cfg = _configured_source_meta(int(time.monotonic() // 30)).get(src) or {}

    # Env overrides for this specific source (works for any source key)
    ek = _env_key(src)
    env_label = os.environ.get(f"{_ENV_PREFIX_NAME}{ek}")
    env_color = _normalize_hex_color(os.environ.get(f"{_ENV_PREFIX_COLOR}{ek}"))

    label = (env_label or cfg.get("label") or "").strip() or _humanize_source(src)
    color = env_color or _normalize_hex_color(cfg.get("color")) or _auto_color(src)

    return SourceMeta(source=src, label=label, color=color)


def apply_user_source_overrides(
    meta: SourceMeta, source_colors: dict[str, str] | None
) -> SourceMeta:
    """Apply per-user source color overrides (if any).

    Only color is currently overridable. If the user has no override for a
    given source, the configured/default color is used.
    """
    if not source_colors or not isinstance(source_colors, dict):
        return meta
    raw = source_colors.get(meta.source)
    col = normalize_hex_color(raw)
    if col:
        return SourceMeta(source=meta.source, label=meta.label, color=col)
    return meta
