import { NextRequest, NextResponse } from 'next/server';
import { PERSON_HEADER } from "@/lib/personHeader";

const BACKEND_URL = process.env.INTERNAL_BACKEND_URL || process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8000';

export async function POST(request: NextRequest) {
  try {
    // Browsers with an older copy of the app send no body.
    const body = await request.text();
    const sessionCookie = request.cookies.get('session')?.value;
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (sessionCookie) {
      headers['Cookie'] = `session=${sessionCookie}`;
    }
    // Whose page asks. The server refuses it when somebody else is signed in.
    const person = request.headers.get(PERSON_HEADER);
    if (person) headers[PERSON_HEADER] = person;

    const res = await fetch(`${BACKEND_URL}/api/analyze`, {
      method: 'POST',
      headers,
      body: body || undefined,
      cache: 'no-store',
    });

    const data = await res.text();
    return new NextResponse(data, {
      status: res.status,
      headers: { 'Content-Type': res.headers.get('content-type') || 'application/json' },
    });
  } catch (error: any) {
    return NextResponse.json(
      { detail: `Proxy to backend failed: ${error.message}` },
      { status: 502 }
    );
  }
}
