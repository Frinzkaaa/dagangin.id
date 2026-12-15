"""Entrypoint aplikasi web Flask Dagangin (dipakai Vercel & desktop launcher)."""

from __future__ import annotations

from dagangin import create_app

app = create_app()
