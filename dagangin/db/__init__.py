"""Data Access Layer PostgreSQL (psycopg 3) yang modular per domain."""

from dagangin.db.connection import (
    ALL_PAYMENT_METHODS,
    ALL_PERMISSIONS,
    INVOICE_LOCK_KEY,
    ROLE_DEFAULT_PERMISSIONS,
    SCHEMA_VERSION,
    ConnectionBase,
    DBConfig,
    DatabaseError,
    _env_url,
    default_settings,
    normalize_settings,
    parse_permissions,
)
from dagangin.db.customers import CustomersMixin
from dagangin.db.orders import OrdersMixin
from dagangin.db.products import ProductsMixin
from dagangin.db.reports import ReportsMixin
from dagangin.db.settings import SettingsMixin
from dagangin.db.users import UsersMixin


class Database(
    SettingsMixin,
    UsersMixin,
    ProductsMixin,
    CustomersMixin,
    OrdersMixin,
    ReportsMixin,
    ConnectionBase,
):
    """Data Access Layer utama Dagangin."""


__all__ = [
    "ALL_PAYMENT_METHODS",
    "ALL_PERMISSIONS",
    "DBConfig",
    "Database",
    "DatabaseError",
    "INVOICE_LOCK_KEY",
    "ROLE_DEFAULT_PERMISSIONS",
    "SCHEMA_VERSION",
    "_env_url",
    "default_settings",
    "normalize_settings",
    "parse_permissions",
]
