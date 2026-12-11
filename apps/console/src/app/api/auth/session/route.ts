import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import {
  extractSession,
  isProductionEnv,
  SESSION_COOKIE_NAME,
  signSessionToken,
  UserRole,
  verifyReviewerElevationKey,
} from "@/lib/auth";

export const dynamic = "force-dynamic";

const PERSONAS: Record<UserRole, { user: string; title: string }> = {
  engineer: {
    user: "m.chen@datum.eng",
    title: "Mechanical Design Engineer",
  },
  reviewer: {
    user: "a.vance@datum.eng",
    title: "Principal Design Reviewer",
  },
};

const sessionBodySchema = z.object({
  role: z.enum(["engineer", "reviewer"]),
  user: z.string().email().optional(),
  elevation_key: z.string().optional(),
});

export async function GET(req: NextRequest) {
  const existing = extractSession(req);
  if (existing) {
    return NextResponse.json({
      authenticated: true,
      user: existing.user,
      role: existing.role,
      title: PERSONAS[existing.role].title,
    });
  }

  // Least-privilege default persona: anonymous visitors receive an engineer
  // session (can browse & submit CRs, receives 403 Forbidden on commit/restore).
  // Reviewer privileges require explicit POST /api/auth/session elevation with
  // a valid elevation_key matching DATUM_REVIEWER_KEY.
  const defaultRole: UserRole = "engineer";
  const user = PERSONAS[defaultRole].user;

  let token: string;
  try {
    token = signSessionToken(user, defaultRole);
  } catch (err) {
    return NextResponse.json(
      {
        error:
          err instanceof Error
            ? err.message
            : "Session signing unavailable (missing DATUM_AUTH_SECRET)",
      },
      { status: 503 }
    );
  }

  const res = NextResponse.json({
    authenticated: true,
    user,
    role: defaultRole,
    title: PERSONAS[defaultRole].title,
    token,
  });
  res.cookies.set(SESSION_COOKIE_NAME, token, {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 86_400,
  });
  return res;
}

export async function POST(req: NextRequest) {
  try {
    const raw = await req.json();
    const parsed = sessionBodySchema.safeParse(raw);
    if (!parsed.success) {
      return NextResponse.json(
        { error: "Invalid session role payload", details: parsed.error.flatten() },
        { status: 400 }
      );
    }

    const role = parsed.data.role;

    if (role === "reviewer") {
      const providedKey = parsed.data.elevation_key?.trim() ?? "";
      let keyValid = false;
      try {
        keyValid = verifyReviewerElevationKey(providedKey);
      } catch (err) {
        return NextResponse.json(
          {
            error:
              err instanceof Error
                ? err.message
                : "Reviewer elevation is disabled in production without DATUM_REVIEWER_KEY",
          },
          { status: 503 }
        );
      }

      if (!keyValid) {
        return NextResponse.json(
          {
            error: isProductionEnv()
              ? "Valid elevation_key matching DATUM_REVIEWER_KEY is required to elevate to reviewer"
              : "Invalid elevation_key for reviewer role (set DATUM_REVIEWER_KEY; see apps/console/.env.example for non-prod dev key)",
          },
          { status: 403 }
        );
      }
    }

    const user = parsed.data.user ?? PERSONAS[role].user;
    let token: string;
    try {
      token = signSessionToken(user, role);
    } catch (err) {
      return NextResponse.json(
        {
          error:
            err instanceof Error
              ? err.message
              : "Session signing unavailable (missing DATUM_AUTH_SECRET)",
        },
        { status: 503 }
      );
    }

    const res = NextResponse.json({
      authenticated: true,
      user,
      role,
      title: PERSONAS[role].title,
      token,
    });
    res.cookies.set(SESSION_COOKIE_NAME, token, {
      httpOnly: true,
      sameSite: "lax",
      path: "/",
      maxAge: 86_400,
    });
    return res;
  } catch {
    return NextResponse.json({ error: "Invalid JSON body" }, { status: 400 });
  }
}
