import { NextRequest, NextResponse } from 'next/server';

const BACKEND_URL = process.env.INTERNAL_BACKEND_URL || process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8000';

type Context = { params: Promise<{ action: string }> };

async function forward(request: NextRequest, { params }: Context, init: { method: string; body?: string }) {
  const { action } = await params;
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  const session = request.cookies.get('session')?.value;
  if (session) headers['Cookie'] = `session=${encodeURIComponent(session)}`;

  // Deliberately do NOT forward the incoming X-Forwarded-For: it is
  // client-controlled here, and the backend only trusts it when the operator
  // sets TRUST_PROXY_HEADERS behind a proxy that appends the real address.
  const res = await fetch(`${BACKEND_URL}/api/auth/${encodeURIComponent(action)}`, {
    ...init,
    headers,
    cache: 'no-store',
    // The session is for our own backend only, so it does not follow a redirect.
    redirect: 'manual',
  });

  const response = new NextResponse(await res.text(), {
    status: res.status,
    headers: { 'Content-Type': res.headers.get('content-type') || 'application/json' },
  });
  for (const cookie of res.headers.getSetCookie()) response.headers.append('set-cookie', cookie);
  return response;
}

const unreachable = (error: any) =>
  NextResponse.json({ detail: `Proxy to backend failed: ${error.message}` }, { status: 502 });

export async function GET(request: NextRequest, context: Context) {
  return forward(request, context, { method: 'GET' }).catch(unreachable);
}

export async function POST(request: NextRequest, context: Context) {
  return forward(request, context, { method: 'POST', body: await request.text() }).catch(unreachable);
}
