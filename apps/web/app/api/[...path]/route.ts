import type { NextRequest } from "next/server";

const FORWARDED_HEADERS = [
  "accept",
  "content-type",
  "cookie",
  "origin",
  "referer",
  "x-csrftoken",
  "x-request-id",
  "x-requested-with",
];
const RESPONSE_HOP_HEADERS = [
  "connection",
  "content-encoding",
  "content-length",
  "keep-alive",
  "transfer-encoding",
  "upgrade",
];

function getApiOrigin() {
  if (process.env.API_INTERNAL_URL) return process.env.API_INTERNAL_URL;
  if (process.env.API_INTERNAL_HOST) return `http://${process.env.API_INTERNAL_HOST}:8000`;
  return "http://localhost:8000";
}

async function proxy(request: NextRequest) {
  const target = new URL(getApiOrigin());
  const requestPath = request.nextUrl.pathname;
  target.pathname = requestPath.endsWith("/") ? requestPath : `${requestPath}/`;
  target.search = request.nextUrl.search;

  const headers = new Headers();
  for (const name of FORWARDED_HEADERS) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }

  const init: RequestInit = {
    method: request.method,
    headers,
    redirect: "manual",
    cache: "no-store",
    signal: request.signal,
  };
  if (request.method !== "GET" && request.method !== "HEAD") {
    init.body = await request.arrayBuffer();
  }

  try {
    const upstream = await fetch(target, init);
    const responseHeaders = new Headers(upstream.headers);
    for (const name of RESPONSE_HOP_HEADERS) responseHeaders.delete(name);
    if (!responseHeaders.has("cache-control")) responseHeaders.set("cache-control", "no-store");
    return new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: responseHeaders,
    });
  } catch {
    return Response.json(
      {
        error: {
          code: "api_unavailable",
          message: "A API não está disponível no momento.",
          details: {},
        },
      },
      { status: 502, headers: { "Cache-Control": "no-store" } },
    );
  }
}

export const GET = proxy;
export const HEAD = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
export const OPTIONS = proxy;
