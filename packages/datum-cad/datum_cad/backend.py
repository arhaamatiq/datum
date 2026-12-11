"""Abstract CAD backend contract and isolated revision store with atomic optimistic locking."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import uuid
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from datum_cad.schemas import AssemblySnapshot, ParameterEditOp


class RevisionError(RuntimeError):
    """Base error for revision store operations."""


class StaleRevisionError(RevisionError):
    """Raised when a commit or edit targets an outdated base version or revision ID."""

    def __init__(
        self,
        assembly_id: str,
        expected_version: int,
        actual_version: int,
        expected_revision_id: str | None = None,
        actual_revision_id: str | None = None,
    ) -> None:
        self.assembly_id = assembly_id
        self.expected_version = expected_version
        self.actual_version = actual_version
        self.expected_revision_id = expected_revision_id
        self.actual_revision_id = actual_revision_id
        super().__init__(
            f"Stale revision conflict for assembly '{assembly_id}': "
            f"expected version={expected_version} (rev={expected_revision_id}), "
            f"actual head version={actual_version} (rev={actual_revision_id})"
        )


class RevisionNotFoundError(RevisionError):
    """Raised when a referenced assembly or revision does not exist."""


class ArtifactDigest(BaseModel):
    path: str
    relative_name: str
    sha256: str
    size_bytes: int


class RevisionRecord(BaseModel):
    """Immutable metadata record for an isolated working or committed CAD revision."""

    assembly_id: str
    family: str
    revision_id: str
    parent_revision_id: str | None = None
    version: int
    status: str = "working"  # "source" | "working" | "staged" | "committed" | "rolled_back"
    working_dir: str
    snapshot_path: str
    parameter_values: dict[str, float] = Field(default_factory=dict)
    artifact_digests: dict[str, ArtifactDigest] = Field(default_factory=dict)
    manifest_sha256: str = ""
    commit_message: str = ""
    approved_by: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class HeadState(BaseModel):
    assembly_id: str
    family: str
    source_revision_id: str
    head_revision_id: str
    version: int
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_json(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


class RevisionStore:
    """Isolated revision manager enforcing source immutability and optimistic locking.

    Directory layout under ``root_dir``:
      <root>/<assembly_id>/
        source/                # Immutable baseline snapshot & manifest (never mutated)
        revisions/<rev_id>/    # Isolated working directory per revision
        head.json              # Atomically swapped head pointer (version + head_revision_id)
    """

    def __init__(self, root_dir: str | Path | None = None) -> None:
        if root_dir is None:
            self._owns_tempdir = True
            self.root_dir = Path(tempfile.mkdtemp(prefix="datum_revisions_"))
        else:
            self._owns_tempdir = False
            self.root_dir = Path(root_dir).resolve()
            self.root_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def close(self) -> None:
        if self._owns_tempdir and self.root_dir.exists():
            shutil.rmtree(self.root_dir, ignore_errors=True)

    def _assembly_dir(self, assembly_id: str) -> Path:
        safe = assembly_id.replace("/", "_").replace("..", "_")
        return self.root_dir / safe

    def _head_path(self, assembly_id: str) -> Path:
        return self._assembly_dir(assembly_id) / "head.json"

    def _revision_dir(self, assembly_id: str, revision_id: str) -> Path:
        return self._assembly_dir(assembly_id) / "revisions" / revision_id

    def _source_dir(self, assembly_id: str) -> Path:
        return self._assembly_dir(assembly_id) / "source"

    def allocate_revision_dir(self, assembly_id: str, revision_id: str | None = None) -> tuple[str, Path]:
        rev_id = revision_id or f"rev-{uuid.uuid4().hex[:12]}"
        rev_dir = self._revision_dir(assembly_id, rev_id)
        rev_dir.mkdir(parents=True, exist_ok=True)
        return rev_id, rev_dir

    def _collect_artifact_digests(self, rev_dir: Path, snapshot: AssemblySnapshot) -> dict[str, ArtifactDigest]:
        digests: dict[str, ArtifactDigest] = {}
        candidate_paths: list[Path] = []
        if snapshot.step_path:
            candidate_paths.append(Path(snapshot.step_path))
        if snapshot.stl_path:
            candidate_paths.append(Path(snapshot.stl_path))
        for p in snapshot.component_stl_paths.values():
            candidate_paths.append(Path(p))
        for p in candidate_paths:
            if p.exists() and p.is_file():
                try:
                    rel = str(p.resolve().relative_to(rev_dir.resolve()))
                except ValueError:
                    rel = p.name
                digests[rel] = ArtifactDigest(
                    path=str(p),
                    relative_name=rel,
                    sha256=sha256_file(p),
                    size_bytes=p.stat().st_size,
                )
        return digests

    def initialize_source(
        self,
        snapshot: AssemblySnapshot,
        source_files: list[str | Path] | None = None,
    ) -> RevisionRecord:
        """Persist an immutable source baseline and initialize HEAD at version 1."""
        with self._lock:
            src_dir = self._source_dir(snapshot.assembly_id)
            if self._head_path(snapshot.assembly_id).exists():
                return self.get_revision_record(snapshot.assembly_id, self.get_head(snapshot.assembly_id).source_revision_id)

            src_dir.mkdir(parents=True, exist_ok=True)
            rev_dir = self._revision_dir(snapshot.assembly_id, snapshot.revision_id)
            rev_dir.mkdir(parents=True, exist_ok=True)

            # Copy any external source files into immutable source archive (read-only)
            for sf in source_files or []:
                sp = Path(sf)
                if sp.exists() and sp.is_file():
                    dst = src_dir / sp.name
                    shutil.copy2(sp, dst)

            snap_json = snapshot.model_dump_json(indent=2)
            src_snap_path = src_dir / "snapshot.json"
            rev_snap_path = rev_dir / "snapshot.json"
            _atomic_write_text(src_snap_path, snap_json)
            _atomic_write_text(rev_snap_path, snap_json)

            digests = self._collect_artifact_digests(rev_dir, snapshot)
            digests["snapshot.json"] = ArtifactDigest(
                path=str(rev_snap_path),
                relative_name="snapshot.json",
                sha256=sha256_file(rev_snap_path),
                size_bytes=rev_snap_path.stat().st_size,
            )

            params = snapshot.parameter_map()
            manifest_payload = {
                "assembly_id": snapshot.assembly_id,
                "family": snapshot.family,
                "revision_id": snapshot.revision_id,
                "parent_revision_id": None,
                "version": snapshot.version,
                "parameter_values": params,
                "artifact_digests": {k: v.model_dump() for k, v in digests.items()},
            }
            record = RevisionRecord(
                assembly_id=snapshot.assembly_id,
                family=snapshot.family,
                revision_id=snapshot.revision_id,
                parent_revision_id=None,
                version=snapshot.version,
                status="source",
                working_dir=str(rev_dir),
                snapshot_path=str(rev_snap_path),
                parameter_values=params,
                artifact_digests=digests,
                manifest_sha256=sha256_json(manifest_payload),
            )
            _atomic_write_text(src_dir / "manifest.json", record.model_dump_json(indent=2))
            _atomic_write_text(rev_dir / "manifest.json", record.model_dump_json(indent=2))

            head = HeadState(
                assembly_id=snapshot.assembly_id,
                family=snapshot.family,
                source_revision_id=snapshot.revision_id,
                head_revision_id=snapshot.revision_id,
                version=snapshot.version,
            )
            _atomic_write_text(self._head_path(snapshot.assembly_id), head.model_dump_json(indent=2))
            return record

    def save_working_revision(
        self,
        snapshot: AssemblySnapshot,
        rev_dir: Path,
        status: str = "working",
    ) -> RevisionRecord:
        """Persist an isolated working/staged revision without touching source or HEAD."""
        with self._lock:
            rev_dir.mkdir(parents=True, exist_ok=True)
            snap_path = rev_dir / "snapshot.json"
            _atomic_write_text(snap_path, snapshot.model_dump_json(indent=2))

            digests = self._collect_artifact_digests(rev_dir, snapshot)
            digests["snapshot.json"] = ArtifactDigest(
                path=str(snap_path),
                relative_name="snapshot.json",
                sha256=sha256_file(snap_path),
                size_bytes=snap_path.stat().st_size,
            )
            params = snapshot.parameter_map()
            manifest_payload = {
                "assembly_id": snapshot.assembly_id,
                "family": snapshot.family,
                "revision_id": snapshot.revision_id,
                "parent_revision_id": snapshot.parent_revision_id,
                "version": snapshot.version,
                "parameter_values": params,
                "artifact_digests": {k: v.model_dump() for k, v in digests.items()},
            }
            record = RevisionRecord(
                assembly_id=snapshot.assembly_id,
                family=snapshot.family,
                revision_id=snapshot.revision_id,
                parent_revision_id=snapshot.parent_revision_id,
                version=snapshot.version,
                status=status,
                working_dir=str(rev_dir),
                snapshot_path=str(snap_path),
                parameter_values=params,
                artifact_digests=digests,
                manifest_sha256=sha256_json(manifest_payload),
            )
            _atomic_write_text(rev_dir / "manifest.json", record.model_dump_json(indent=2))
            return record

    def stage_revision(self, assembly_id: str, revision_id: str) -> RevisionRecord:
        """Mark an existing isolated working revision as staged for human review."""
        with self._lock:
            rec = self.get_revision_record(assembly_id, revision_id)
            if rec.status == "source":
                raise RevisionError("Cannot stage immutable source revision directly")
            updated = rec.model_copy(update={"status": "staged"})
            rev_dir = self._revision_dir(assembly_id, revision_id)
            _atomic_write_text(rev_dir / "manifest.json", updated.model_dump_json(indent=2))
            return updated

    def commit_revision(
        self,
        assembly_id: str,
        revision_id: str,
        expected_base_version: int,
        expected_base_revision_id: str | None = None,
        approved_by: str | None = None,
        commit_message: str = "",
    ) -> RevisionRecord:
        """Atomically advance HEAD to revision_id using optimistic base_version locking.

        Raises StaleRevisionError if HEAD has moved since the working revision was branched.
        Never mutates the immutable source directory.
        """
        with self._lock:
            head = self.get_head(assembly_id)
            if head.version != expected_base_version:
                raise StaleRevisionError(
                    assembly_id=assembly_id,
                    expected_version=expected_base_version,
                    actual_version=head.version,
                    expected_revision_id=expected_base_revision_id,
                    actual_revision_id=head.head_revision_id,
                )
            if expected_base_revision_id is not None and head.head_revision_id != expected_base_revision_id:
                raise StaleRevisionError(
                    assembly_id=assembly_id,
                    expected_version=expected_base_version,
                    actual_version=head.version,
                    expected_revision_id=expected_base_revision_id,
                    actual_revision_id=head.head_revision_id,
                )

            rec = self.get_revision_record(assembly_id, revision_id)
            descends, intervening = self.trace_lineage(
                assembly_id, revision_id, head.head_revision_id
            )
            has_intervening_commit = any(r.status == "committed" for r in intervening)
            if not descends or has_intervening_commit:
                raise StaleRevisionError(
                    assembly_id=assembly_id,
                    expected_version=expected_base_version,
                    actual_version=head.version,
                    expected_revision_id=rec.parent_revision_id,
                    actual_revision_id=head.head_revision_id,
                )

            new_version = head.version + 1
            snap = self.load_snapshot(assembly_id, revision_id)
            committed_snap = snap.model_copy(update={"version": new_version})
            rev_dir = self._revision_dir(assembly_id, revision_id)
            snap_path = rev_dir / "snapshot.json"
            _atomic_write_text(snap_path, committed_snap.model_dump_json(indent=2))

            digests = self._collect_artifact_digests(rev_dir, committed_snap)
            digests["snapshot.json"] = ArtifactDigest(
                path=str(snap_path),
                relative_name="snapshot.json",
                sha256=sha256_file(snap_path),
                size_bytes=snap_path.stat().st_size,
            )
            params = committed_snap.parameter_map()
            manifest_payload = {
                "assembly_id": committed_snap.assembly_id,
                "family": committed_snap.family,
                "revision_id": committed_snap.revision_id,
                "parent_revision_id": committed_snap.parent_revision_id,
                "version": new_version,
                "parameter_values": params,
                "artifact_digests": {k: v.model_dump() for k, v in digests.items()},
            }
            updated_rec = rec.model_copy(
                update={
                    "version": new_version,
                    "status": "committed",
                    "approved_by": approved_by,
                    "commit_message": commit_message,
                    "artifact_digests": digests,
                    "manifest_sha256": sha256_json(manifest_payload),
                }
            )
            _atomic_write_text(rev_dir / "manifest.json", updated_rec.model_dump_json(indent=2))

            new_head = HeadState(
                assembly_id=assembly_id,
                family=head.family,
                source_revision_id=head.source_revision_id,
                head_revision_id=revision_id,
                version=new_version,
            )
            _atomic_write_text(self._head_path(assembly_id), new_head.model_dump_json(indent=2))
            return updated_rec

    def rollback_to_revision(
        self,
        assembly_id: str,
        target_revision_id: str,
        reason: str = "rollback",
    ) -> RevisionRecord:
        """Restore HEAD to a prior revision by creating a new monotonic version pointer.

        Preserves full audit lineage and never mutates the target revision or source directory.
        """
        with self._lock:
            head = self.get_head(assembly_id)
            target_snap = self.load_snapshot(assembly_id, target_revision_id)
            new_rev_id, rev_dir = self.allocate_revision_dir(assembly_id)
            new_version = head.version + 1
            restored_snap = target_snap.model_copy(
                update={
                    "revision_id": new_rev_id,
                    "parent_revision_id": head.head_revision_id,
                    "version": new_version,
                    "created_at": datetime.now(UTC),
                }
            )
            rec = self.save_working_revision(restored_snap, rev_dir, status="committed")
            rec = rec.model_copy(update={"commit_message": f"Rollback to {target_revision_id}: {reason}"})
            _atomic_write_text(rev_dir / "manifest.json", rec.model_dump_json(indent=2))

            new_head = HeadState(
                assembly_id=assembly_id,
                family=head.family,
                source_revision_id=head.source_revision_id,
                head_revision_id=new_rev_id,
                version=new_version,
            )
            _atomic_write_text(self._head_path(assembly_id), new_head.model_dump_json(indent=2))
            return rec

    def get_head(self, assembly_id: str) -> HeadState:
        path = self._head_path(assembly_id)
        if not path.exists():
            raise RevisionNotFoundError(f"Assembly '{assembly_id}' not initialized in revision store")
        return HeadState.model_validate_json(path.read_text(encoding="utf-8"))

    def get_source_manifest(self, assembly_id: str) -> RevisionRecord:
        path = self._source_dir(assembly_id) / "manifest.json"
        if not path.exists():
            raise RevisionNotFoundError(f"Source manifest missing for assembly '{assembly_id}'")
        return RevisionRecord.model_validate_json(path.read_text(encoding="utf-8"))

    def get_revision_record(self, assembly_id: str, revision_id: str) -> RevisionRecord:
        path = self._revision_dir(assembly_id, revision_id) / "manifest.json"
        if not path.exists():
            raise RevisionNotFoundError(
                f"Revision '{revision_id}' not found for assembly '{assembly_id}'"
            )
        return RevisionRecord.model_validate_json(path.read_text(encoding="utf-8"))

    def load_snapshot(self, assembly_id: str, revision_id: str | None = None) -> AssemblySnapshot:
        if revision_id is None:
            revision_id = self.get_head(assembly_id).head_revision_id
        path = self._revision_dir(assembly_id, revision_id) / "snapshot.json"
        if not path.exists():
            raise RevisionNotFoundError(
                f"Snapshot for revision '{revision_id}' not found for assembly '{assembly_id}'"
            )
        return AssemblySnapshot.model_validate_json(path.read_text(encoding="utf-8"))

    def list_revisions(self, assembly_id: str) -> list[RevisionRecord]:
        revs_root = self._assembly_dir(assembly_id) / "revisions"
        if not revs_root.exists():
            return []
        records: list[RevisionRecord] = []
        for entry in sorted(revs_root.iterdir()):
            manifest = entry / "manifest.json"
            if manifest.exists():
                records.append(RevisionRecord.model_validate_json(manifest.read_text(encoding="utf-8")))
        records.sort(key=lambda r: (r.version, r.created_at))
        return records

    def trace_lineage(
        self,
        assembly_id: str,
        revision_id: str,
        ancestor_revision_id: str,
        *,
        max_hops: int = 64,
    ) -> tuple[bool, list[RevisionRecord]]:
        """Walk parent_revision_id links from revision_id back to ancestor_revision_id.

        Returns ``(found, intervening_records)`` where ``intervening_records`` lists
        strict intermediate revisions between ``revision_id`` and ``ancestor_revision_id``.
        """
        if revision_id == ancestor_revision_id:
            return True, []
        intervening: list[RevisionRecord] = []
        visited: set[str] = {revision_id}
        try:
            cur = self.get_revision_record(assembly_id, revision_id)
        except RevisionNotFoundError:
            return False, []
        for _ in range(max_hops):
            parent_id = cur.parent_revision_id
            if parent_id is None:
                return False, intervening
            if parent_id == ancestor_revision_id:
                return True, intervening
            if parent_id in visited:
                return False, intervening
            visited.add(parent_id)
            try:
                cur = self.get_revision_record(assembly_id, parent_id)
            except RevisionNotFoundError:
                return False, intervening
            intervening.append(cur)
        return False, intervening

    def verify_manifest(self, assembly_id: str, revision_id: str) -> bool:
        """Verify all SHA-256 digests and manifest hash for a revision."""
        rec = self.get_revision_record(assembly_id, revision_id)
        for digest in rec.artifact_digests.values():
            p = Path(digest.path)
            if not p.exists():
                return False
            if sha256_file(p) != digest.sha256:
                return False
        manifest_payload = {
            "assembly_id": rec.assembly_id,
            "family": rec.family,
            "revision_id": rec.revision_id,
            "parent_revision_id": rec.parent_revision_id,
            "version": rec.version,
            "parameter_values": rec.parameter_values,
            "artifact_digests": {k: v.model_dump() for k, v in rec.artifact_digests.items()},
        }
        return sha256_json(manifest_payload) == rec.manifest_sha256

    def verify_source_immutability(self, assembly_id: str) -> bool:
        """Verify that the immutable source snapshot has not been modified."""
        src_manifest = self.get_source_manifest(assembly_id)
        src_snap = self._source_dir(assembly_id) / "snapshot.json"
        if not src_snap.exists():
            return False
        expected_digest = src_manifest.artifact_digests.get("snapshot.json")
        if expected_digest is None:
            return False
        return sha256_file(src_snap) == expected_digest.sha256


class CADBackend(ABC):
    """Unified typed interface shared by OpenCASCADE and native SOLIDWORKS backends."""

    @abstractmethod
    def inspect_assembly(
        self,
        assembly_id: str,
        revision_id: str | None = None,
    ) -> AssemblySnapshot:
        """Inspect current or specified revision of an assembly."""

    @abstractmethod
    def apply_changes(
        self,
        assembly_id: str,
        edits: list[ParameterEditOp],
        base_revision_id: str | None = None,
        base_version: int | None = None,
        export_artifacts: bool = False,
    ) -> AssemblySnapshot:
        """Apply parameter edits into an isolated working revision and rebuild geometry."""

    @abstractmethod
    def export_meshes(
        self,
        assembly_id: str,
        revision_id: str | None = None,
        output_dir: str | Path | None = None,
        export_step: bool = True,
        export_stl: bool = True,
    ) -> dict[str, Any]:
        """Export STEP and combined/per-component STL files for a revision."""

    @abstractmethod
    def close(self) -> None:
        """Release backend resources."""
