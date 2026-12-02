import { NextRequest, NextResponse } from "next/server";
import { cookieName, createSessionToken, sessionCookieOptions, verifyDashboardPassword } from "@/lib/auth";

export const runtime = "nodejs";

export async function POST(request: NextRequest) {
  try {
    const body = await request.json();
    const password = typeof body?.password === "string" ? body.password : "";
    if (!verifyDashboardPassword(password)) {
      return NextResponse.json({ detail: "Contraseña incorrecta." }, { status: 401 });
    }
    const response = NextResponse.json({ authenticated: true });
    response.cookies.set(cookieName(), createSessionToken(), sessionCookieOptions());
    return response;
  } catch (error) {
    const message = error instanceof Error ? error.message : "No se pudo iniciar sesión.";
    return NextResponse.json({ detail: message }, { status: 500 });
  }
}
