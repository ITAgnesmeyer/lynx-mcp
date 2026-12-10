"""Session fence: remembered (projectId, controlEpoch, revision) plus snapshots.

Rules from PLAN.md sec. 2/sec. 4:
- Write tools refuse without a fresh read state, with a clear instruction
  ("call lynx_read/lynx_status first").
- A `changed` error from LYNX marks the cache as stale.
- Fence fields are injected server-side; values the model sends are ignored.
- `gap: true` in changes -> force a re-read.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class FenceState:
    project_id: str | None = None
    control_epoch: str | None = None
    revision: int | None = None
    document_hash: str | None = None
    snapshot_id: str | None = None      # active, still valid project.read snapshot

    @property
    def fresh(self) -> bool:
        return None not in (self.project_id, self.control_epoch, self.revision)


class Fence:
    """In-memory memory of one MCP session (no persistent cache)."""

    def __init__(self) -> None:
        self.state = FenceState()
        self.stale_reason: str | None = None

    def observe(self, **fields) -> None:
        """Refreshes the observed fields from a read/status reply."""
        for key, value in fields.items():
            if value is not None and hasattr(self.state, key):
                setattr(self.state, key, value)
        self.stale_reason = None

    def observe_snapshot(self, meta: dict) -> None:
        """Stores snapshotId/documentHash plus the triple from project.read (for writes)."""
        self.observe(
            project_id=meta.get("projectId"),
            control_epoch=meta.get("controlEpoch"),
            revision=meta.get("revision"),
            document_hash=meta.get("documentHash"),
            snapshot_id=meta.get("snapshotId"),
        )

    def take_snapshot(self) -> dict | None:
        """snapshotId/documentHash for project.edit; usable once, then invalidated.

        Every transaction that changes the document invalidates older snapshots
        (per the protocol docs) - so a second write without a new read is
        blocked hard by the server itself.
        """
        if not self.state.snapshot_id:
            return None
        snap = {"snapshotId": self.state.snapshot_id,
                "expectedDocumentHash": self.state.document_hash}
        self.state.snapshot_id = None
        self.state.document_hash = None
        return snap

    def mark_stale(self, reason: str) -> None:
        self.stale_reason = reason
        self.state.snapshot_id = None  # a changed project invalidates snapshots

    def require_fresh(self, intent: str) -> None:
        """Raises StaleFenceError without a fresh state, or once marked stale.

        A `changed`/`gap` event still leaves the triple in place, but we know it
        is no longer trustworthy - read again first (PLAN sec.2).
        """
        if not self.state.fresh:
            raise StaleFenceError(
                f"{intent} needs a fresh project state: call lynx_status or "
                "lynx_read (scope=summary) first."
                + (f" (reason: {self.stale_reason})" if self.stale_reason else "")
            )
        if self.stale_reason:
            raise StaleFenceError(
                f"{intent} was blocked after a state change (reason: "
                f"{self.stale_reason}) - call lynx_status or lynx_read "
                "(scope=summary) first, then re-plan."
            )

    def fence_params(self) -> dict[str, int | str]:
        """Fence fields for a write op; only call this after require_fresh()."""
        pid, epoch, rev = (self.state.project_id, self.state.control_epoch,
                           self.state.revision)
        assert pid is not None and epoch is not None and rev is not None
        # require_fresh() guarantees this - otherwise it would be stale_fence
        return {"projectId": pid, "controlEpoch": epoch, "revision": rev}


class StaleFenceError(RuntimeError):
    pass
