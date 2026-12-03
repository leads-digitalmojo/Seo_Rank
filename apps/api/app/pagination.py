"""Cursor pagination (docs/05): ?limit=50&cursor=... -> {items, next_cursor}.

The cursor encodes (created_at, id) of the last item, so pages stay stable while rows are added.
"""

import base64
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import or_

from app.errors import ApiError

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    raw = f"{created_at.isoformat()}|{row_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        ts, _, rid = raw.partition("|")
        return datetime.fromisoformat(ts), uuid.UUID(rid)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ApiError(422, "validation_error", "Invalid cursor") from exc


def paginate(stmt: Any, created_col: Any, id_col: Any, limit: int, cursor: str | None) -> Any:
    """Newest first. Fetches limit+1 rows so the caller can tell if there is a next page."""
    if cursor:
        ts, rid = decode_cursor(cursor)
        stmt = stmt.where(or_(created_col < ts, (created_col == ts) & (id_col < rid)))
    return stmt.order_by(created_col.desc(), id_col.desc()).limit(limit + 1)
