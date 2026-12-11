import crypto from "node:crypto";

export const GENESIS_HASH = "0".repeat(64);

export interface AuditHashInput {
  prevHash: string;
  assemblyId: string;
  taskId: string;
  actor: string;
  toolName: string;
  resource: string;
  operation: string;
  verdict: string;
  policyName: string;
}

/**
 * Canonical SHA-256 hash chain formula matching PL/pgSQL fn_compute_audit_hash()
 * and Go Exchange service ComputeAuditHash().
 */
export function computeAuditHash(input: AuditHashInput): string {
  const payload = [
    input.prevHash,
    input.assemblyId,
    input.taskId,
    input.actor,
    input.toolName,
    input.resource,
    input.operation,
    input.verdict,
    input.policyName,
  ].join("|");
  return crypto.createHash("sha256").update(payload, "utf8").digest("hex");
}

export interface AuditChainEvent {
  id: string;
  seq: number;
  assemblyId: string;
  taskId: string;
  actor: string;
  toolName: string;
  resource: string;
  operation: string;
  verdict: string;
  policyName: string;
  prevHash: string;
  entryHash: string;
}

/**
 * Verifies a chronologically ordered (ascending seq) sequence of audit events.
 */
export function verifyAuditChain(eventsAsc: AuditChainEvent[]): {
  valid: boolean;
  checkedCount: number;
  brokenAtSeq: number | null;
  reason: string | null;
} {
  if (eventsAsc.length === 0) {
    return { valid: true, checkedCount: 0, brokenAtSeq: null, reason: null };
  }

  for (let i = 0; i < eventsAsc.length; i++) {
    const ev = eventsAsc[i];
    if (i > 0 && ev.prevHash !== eventsAsc[i - 1].entryHash) {
      return {
        valid: false,
        checkedCount: i + 1,
        brokenAtSeq: ev.seq,
        reason: `prev_hash mismatch at seq ${ev.seq}: expected ${eventsAsc[i - 1].entryHash.slice(0, 12)}, got ${ev.prevHash.slice(0, 12)}`,
      };
    }

    const expectedHash = computeAuditHash({
      prevHash: ev.prevHash,
      assemblyId: ev.assemblyId,
      taskId: ev.taskId,
      actor: ev.actor,
      toolName: ev.toolName,
      resource: ev.resource,
      operation: ev.operation,
      verdict: ev.verdict,
      policyName: ev.policyName,
    });

    if (ev.entryHash !== expectedHash) {
      return {
        valid: false,
        checkedCount: i + 1,
        brokenAtSeq: ev.seq,
        reason: `entry_hash digest mismatch at seq ${ev.seq}`,
      };
    }
  }

  return {
    valid: true,
    checkedCount: eventsAsc.length,
    brokenAtSeq: null,
    reason: null,
  };
}
