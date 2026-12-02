import { NextResponse } from "next/server";
import { cookieName, sessionCookieOptions } from "@/lib/auth";

export async function POST() {
  const response = NextResponse.json({ authenticated: false });
  response.cookies.set(cookieName(), "", { ...sessionCookieOptions(), maxAge: 0 });
  return response;
}
