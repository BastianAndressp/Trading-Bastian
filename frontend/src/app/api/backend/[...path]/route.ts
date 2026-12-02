import { NextRequest, NextResponse } from "next/server";
import { cookieName, verifySessionToken } from "@/lib/auth";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

async function proxy(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const authenticated = verifySessionToken(request.cookies.get(cookieName())?.value);
  if (!authenticated) {
    return NextResponse.json({ detail: "Sesión no autorizada." }, { status: 401 });
  }

  const base = process.env.BACKEND_API_URL?.replace(/\/+$/, "");
  const token = process.env.BACKEND_API_TOKEN;
  if (!base || !token) {
    return NextResponse.json({ detail: "Faltan BACKEND_API_URL o BACKEND_API_TOKEN en el frontend." }, { status: 503 });
  }

  const { path } = await context.params;
  const target = `${base}/${path.map(encodeURIComponent).join("/")}${request.nextUrl.search}`;
  const headers = new Headers({ Authorization: `Bearer ${token}` });
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);

  try {
    const upstream = await fetch(target, {
      method: request.method,
      headers,
      body: request.method === "GET" || request.method === "HEAD" ? undefined : await request.arrayBuffer(),
      cache: "no-store",
      signal: AbortSignal.timeout(25_000),
    });
    const responseHeaders = new Headers();
    const upstreamContentType = upstream.headers.get("content-type");
    if (upstreamContentType) responseHeaders.set("content-type", upstreamContentType);
    return new NextResponse(upstream.body, { status: upstream.status, headers: responseHeaders });
  } catch (error) {
    const message = error instanceof Error ? error.message : "Error conectando con el backend.";
    return NextResponse.json({ detail: message }, { status: 502 });
  }
}

export const GET = proxy;
export const POST = proxy;
