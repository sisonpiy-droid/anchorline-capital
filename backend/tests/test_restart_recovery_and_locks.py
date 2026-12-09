"""Tests for restart-safe distributed DB scheduler locks and state survival."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from anchorline.db.session import (
    DatabaseManager,
    acquire_scheduler_lease,
    release_scheduler_lease,
)


def test_scheduler_lease_prevents_overlap_and_recovers_after_crash(
    db_manager: DatabaseManager,
) -> None:
    t0 = datetime(2026, 12, 14, 15, 0, tzinfo=UTC)

    with db_manager.session() as db:
        assert acquire_scheduler_lease(
            db, lock_name="trading_tick", holder_id="worker-A", ttl_seconds=120, now_utc=t0
        )
        # Concurrent worker-B MUST be rejected while lease is active
        assert not acquire_scheduler_lease(
            db,
            lock_name="trading_tick",
            holder_id="worker-B",
            ttl_seconds=120,
            now_utc=t0 + timedelta(seconds=30),
        )

    # Simulate worker-A crashing without releasing; after TTL expires, worker-B recovers cleanly
    with db_manager.session() as db:
        assert acquire_scheduler_lease(
            db,
            lock_name="trading_tick",
            holder_id="worker-B",
            ttl_seconds=120,
            now_utc=t0 + timedelta(seconds=125),
        )
        release_scheduler_lease(
            db,
            lock_name="trading_tick",
            holder_id="worker-B",
            status="SUCCEEDED",
            metadata={"trades_executed": 0},
            now_utc=t0 + timedelta(seconds=130),
        )

    # Immediately available after clean release
    with db_manager.session() as db:
        assert acquire_scheduler_lease(
            db,
            lock_name="trading_tick",
            holder_id="worker-C",
            ttl_seconds=120,
            now_utc=t0 + timedelta(seconds=131),
        )
