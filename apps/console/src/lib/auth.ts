import crypto from "node:crypto";
import { NextRequest } from "next/server";

export type UserRole = "engineer" | "reviewer";

export interface SessionClaims {
  user: string;
  role: UserRole;
  iat: number;
  exp: number;
}

const DEV_AUTH_SECRET = "datum-dev-hmac-secret-2026";
export const DEV_REVIEWER_KEY = "datum-dev-reviewer-key-2026";
export const SESSION_COOKIE_NAME = "datum_session";

export function isProductionEnv(): boolean {
  return (
    process.env.NODE_ENV === "production" ||
    process.env.DATUM_ENV?.toLowerCase() === "production"
  );
}

export function getAuthSecret(): string {
  const configured =
    process.env.DATUM_AUTH_SECRET?.trim() || process.env.AUTH_SECRET?.trim();
  if (configured) {
    return configured;
  }
  if (isProductionEnv()) {
    throw new Error(
      "DATUM_AUTH_SECRET must be set in production (NODE_ENV=production or DATUM_ENV=production)"
    );
  }
  return DEV_AUTH_SECRET;
}

export function getReviewerElevationKey(): string {
  const configured = process.env.DATUM_REVIEWER_KEY?.trim();
  if (configured) {
    return configured;
  }
  if (isProductionEnv()) {
    throw new Error(
      "DATUM_REVIEWER_KEY must be set in production to permit reviewer role elevation"
    );
  }
  return DEV_REVIEWER_KEY;
}

export function verifyReviewerElevationKey(provided: string): boolean {
  if (!provided) return false;
  const expected = getReviewerElevationKey();
  const a = crypto.createHash("sha256").update(provided, "utf8").digest();
  const b = crypto.createHash("sha256").update(expected, "utf8").digest();
  return crypto.timingSafeEqual(a, b);
}

export function signSessionToken(
  user: string,
  role: UserRole,
  ttlSeconds = 86_400
): string {
  const now = Math.floor(Date.now() / 1000);
  const claims: SessionClaims = {
    user,
    role,
    iat: now,
    exp: now + ttlSeconds,
  };
  const payload = Buffer.from(JSON.stringify(claims), "utf8").toString("base64url");
  const sig = crypto
    .createHmac("sha256", getAuthSecret())
    .update(payload)
    .digest("base64url");
  return `${payload}.${sig}`;
}

export function verifySessionToken(token: string): SessionClaims | null {
  const parts = token.split(".");
  if (parts.length !== 2) return null;
  const [payload, sig] = parts;
  let secret: string;
  try {
    secret = getAuthSecret();
  } catch {
    return null;
  }
  const expected = crypto
    .createHmac("sha256", secret)
    .update(payload)
    .digest("base64url");

  const sigBuf = Buffer.from(sig);
  const expBuf = Buffer.from(expected);
  if (sigBuf.length !== expBuf.length || !crypto.timingSafeEqual(sigBuf, expBuf)) {
    return null;
  }

  try {
    const parsed = JSON.parse(
      Buffer.from(payload, "base64url").toString("utf8")
    ) as SessionClaims;
    if (parsed.exp && Math.floor(Date.now() / 1000) > parsed.exp) {
      return null;
    }
    if (parsed.role !== "engineer" && parsed.role !== "reviewer") {
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

export function extractSession(req: NextRequest): SessionClaims | null {
  const authHeader = req.headers.get("authorization");
  if (authHeader && authHeader.toLowerCase().startsWith("bearer ")) {
    const token = authHeader.slice(7).trim();
    return verifySessionToken(token);
  }
  const cookieToken = req.cookies.get(SESSION_COOKIE_NAME)?.value;
  if (cookieToken) {
    return verifySessionToken(cookieToken);
  }
  return null;
}
