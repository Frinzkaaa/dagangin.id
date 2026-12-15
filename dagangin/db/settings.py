"""Operasi pengaturan toko (store_settings) dengan in-memory TTL cache."""

from __future__ import annotations

import time

from dagangin.db.connection import SCHEMA_VERSION, default_settings, normalize_settings

SETTINGS_CACHE_TTL = 30.0


class SettingsMixin:
    _settings_cache: dict | None = None
    _settings_ts: float = 0.0

    def get_settings(self, force: bool = False) -> dict:
        now = time.monotonic()
        if not force and self._settings_cache is not None and (now - self._settings_ts) < SETTINGS_CACHE_TTL:
            return dict(self._settings_cache)
        try:
            with self._cursor() as cur:
                cur.execute("SELECT key, value FROM store_settings")
                raw = {r["key"]: r["value"] for r in cur.fetchall()}
            if raw.get("schema_version") == SCHEMA_VERSION:
                self._schema_ready = True
            normalized = normalize_settings(raw)
            self._settings_cache = normalized
            self._settings_ts = now
            return dict(normalized)
        except Exception:
            return normalize_settings()

    def save_settings(self, updates: dict[str, str]) -> dict:
        allowed = set(default_settings().keys())
        with self._cursor(transactional=True) as cur:
            for key, value in updates.items():
                if key not in allowed:
                    continue
                cur.execute(
                    """
                    INSERT INTO store_settings (key, value, updated_at)
                    VALUES (%s, %s, NOW())
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
                    """,
                    (key, str(value)),
                )
        return self.get_settings(force=True)
