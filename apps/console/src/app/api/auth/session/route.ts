import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import {
  extractSession,
  SESSION_COOKIE_NAME,
  signSessionToken,
  UserRole,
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

  // Default console session issues a signed reviewer token on first load so
  // interactive testing works immediately while still using genuine HMAC auth.
  const defaultRole: UserRole = "reviewer";
  const user = PERSONAS[defaultRole].user;
  const token = signSessionToken(user, defaultRole);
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
    const user = parsed.data.user ?? PERSONAS[role].user;
    const token = signSessionToken(user, role);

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
