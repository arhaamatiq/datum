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
  reasoning?: string;
  payload?: Record<string, unknown> | unknown;
}

/**
 * Serializes any JSON-compatible value into the exact canonical text format
 * produced by PostgreSQL's `jsonb::text` cast (object keys sorted by UTF-8 byte
 * length then bytewise lexicographical order, `": "` and `", "` separators).
 *
 * Guarantees bit-for-bit SHA-256 parity across PL/pgSQL `fn_compute_audit_hash`,
 * TypeScript `computeAuditHash`, and Go `db.ComputeAuditHash`, while eliminating
 * `|` delimiter-injection collisions.
 */
export function canonicalPgJsonbText(value: unknown): string {
  if (value === null || value === undefined) {
    return "null";
  }
  if (typeof value === "boolean") {
    return value ? "true" : "false";
  }
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return "null";
    return Object.is(value, -0) ? "0" : String(value);
  }
  if (typeof value === "string") {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return `[${value.map((el) => canonicalPgJsonbText(el)).join(", ")}]`;
  }
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    const keys = Object.keys(record).filter((k) => record[k] !== undefined);
    keys.sort((a, b) => {
      const ba = Buffer.from(a, "utf8");
      const bb = Buffer.from(b, "utf8");
      if (ba.length !== bb.length) return ba.length - bb.length;
      return Buffer.compare(ba, bb);
    });
    const parts = keys.map(
      (k) => `${JSON.stringify(k)}: ${canonicalPgJsonbText(record[k])}`
    );
    return `{${parts.join(", ")}}`;
  }
  return "null";
}

/**
 * Canonical JSONB SHA-256 hash chain formula matching PL/pgSQL
 * `fn_compute_audit_hash()` and Go Exchange `db.ComputeAuditHash()`.
 * Covers `reasoning` and `payload` and is immune to `|` delimiter injection.
 */
export function computeAuditHash(input: AuditHashInput): string {
  const canonical = canonicalPgJsonbText({
    prev_hash: input.prevHash ?? "",
    assembly_id: input.assemblyId ?? "",
    task_id: input.taskId ?? "",
    actor: input.actor ?? "",
    tool_name: input.toolName ?? "",
    resource: input.resource ?? "",
    operation: input.operation ?? "",
    verdict: input.verdict ?? "",
    policy_name: input.policyName ?? "",
    reasoning: input.reasoning ?? "",
    payload: input.payload ?? {},
  });
  return crypto.createHash("sha256").update(canonical, "utf8").digest("hex");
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
  reasoning?: string;
  payloadJson?: Record<string, unknown>;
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
      reasoning: ev.reasoning ?? "",
      payload: ev.payloadJson ?? {},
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
