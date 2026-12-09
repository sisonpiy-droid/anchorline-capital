"""Agent 12: Audit and Compliance Agent — append-only SHA-256 hash-chained ledger."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from anchorline.db.models import AuditLogRow

GENESIS_HASH = "0" * 64


class AuditLedger:
    """Maintains a tamper-evident, sequential compliance record for every action."""

    @staticmethod
    def _compute_hash(
        *,
        prev_hash: str,
        event_type: str,
        actor: str,
        entity_type: str,
        entity_id: str,
        severity: str,
        summary: str,
        payload: dict[str, Any],
    ) -> str:
        canonical = json.dumps(
            {
                "prev_hash": prev_hash,
                "event_type": event_type,
                "actor": actor,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "severity": severity,
                "summary": summary,
                "payload": payload,
            },
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @classmethod
    def record(
        cls,
        db: Session,
        *,
        event_type: str,
        actor: str,
        entity_type: str,
        entity_id: str,
        summary: str,
        payload: dict[str, Any] | None = None,
        severity: str = "INFO",
    ) -> AuditLogRow:
        last_row = db.execute(
            select(AuditLogRow).order_by(desc(AuditLogRow.id)).limit(1)
        ).scalar_one_or_none()
        prev_hash = last_row.entry_hash if last_row is not None else GENESIS_HASH
        clean_payload = payload or {}
        entry_hash = cls._compute_hash(
            prev_hash=prev_hash,
            event_type=event_type,
            actor=actor,
            entity_type=entity_type,
            entity_id=entity_id,
            severity=severity,
            summary=summary,
            payload=clean_payload,
        )
        row = AuditLogRow(
            event_type=event_type,
            actor=actor,
            entity_type=entity_type,
            entity_id=entity_id,
            severity=severity,
            summary=summary,
            payload_json=clean_payload,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )
        db.add(row)
        db.flush()
        return row

    @classmethod
    def verify_chain(cls, db: Session) -> tuple[bool, int]:
        """Re-compute hashes across the entire audit table to verify zero tampering."""
        rows = list(db.execute(select(AuditLogRow).order_by(AuditLogRow.id.asc())).scalars())
        expected_prev = GENESIS_HASH
        for row in rows:
            if row.prev_hash != expected_prev:
                return False, len(rows)
            recomputed = cls._compute_hash(
                prev_hash=row.prev_hash,
                event_type=row.event_type,
                actor=row.actor,
                entity_type=row.entity_type,
                entity_id=row.entity_id,
                severity=row.severity,
                summary=row.summary,
                payload=row.payload_json or {},
            )
            if recomputed != row.entry_hash:
                return False, len(rows)
            expected_prev = row.entry_hash
        return True, len(rows)
