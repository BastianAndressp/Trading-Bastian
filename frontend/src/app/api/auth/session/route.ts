import { NextRequest, NextResponse } from "next/server";
import { cookieName, verifySessionToken } from "@/lib/auth";

export const runtime = "nodejs";

export async function GET(request: NextRequest) {
  const authenticated = verifySessionToken(request.cookies.get(cookieName())?.value);
  return NextResponse.json({ authenticated });
}
