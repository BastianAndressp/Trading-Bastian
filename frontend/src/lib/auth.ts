import { createHmac, timingSafeEqual } from "node:crypto";

const COOKIE_NAME = "futures_dashboard_session";
const SESSION_TTL_SECONDS = 12 * 60 * 60;

function sessionSecret(): string {
  const secret = process.env.SESSION_SECRET;
  if (!secret || secret.length < 32) {
    throw new Error("SESSION_SECRET debe tener al menos 32 caracteres.");
  }
  return secret;
}

function signature(timestamp: string): string {
  return createHmac("sha256", sessionSecret()).update(timestamp).digest("hex");
}

export function createSessionToken(): string {
  const timestamp = Math.floor(Date.now() / 1000).toString();
  return `${timestamp}.${signature(timestamp)}`;
}

export function verifySessionToken(token?: string): boolean {
  if (!token) return false;
  const [timestamp, supplied, extra] = token.split(".");
  if (!timestamp || !supplied || extra) return false;
  const issuedAt = Number(timestamp);
  const now = Math.floor(Date.now() / 1000);
  if (!Number.isFinite(issuedAt) || issuedAt > now + 60 || now - issuedAt > SESSION_TTL_SECONDS) {
    return false;
  }
  try {
    const expectedBuffer = Buffer.from(signature(timestamp), "hex");
    const suppliedBuffer = Buffer.from(supplied, "hex");
    return expectedBuffer.length === suppliedBuffer.length && timingSafeEqual(expectedBuffer, suppliedBuffer);
  } catch {
    return false;
  }
}

export function cookieName(): string {
  return COOKIE_NAME;
}

export function sessionCookieOptions() {
  return {
    httpOnly: true,
    secure: process.env.COOKIE_SECURE ? process.env.COOKIE_SECURE === "true" : process.env.NODE_ENV === "production",
    sameSite: "lax" as const,
    path: "/",
    maxAge: SESSION_TTL_SECONDS,
  };
}

export function verifyDashboardPassword(candidate: string): boolean {
  const expected = process.env.DASHBOARD_PASSWORD;
  if (!expected) return false;
  const a = Buffer.from(candidate, "utf8");
  const b = Buffer.from(expected, "utf8");
  return a.length === b.length && timingSafeEqual(a, b);
}
