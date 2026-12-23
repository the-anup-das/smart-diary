import { NextResponse } from 'next/server'
import type { NextRequest } from 'next/server'
import { decrypt } from './lib/auth'

const BACKEND_URL = process.env.INTERNAL_BACKEND_URL || process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8000';

/** True when the server no longer accepts a session whose signature is right: it was ended on another device. */
async function wasEnded(session: string): Promise<boolean> {
  try {
    const res = await fetch(`${BACKEND_URL}/api/users/me`, {
      headers: { Cookie: `session=${session}` },
      cache: 'no-store',
      signal: AbortSignal.timeout(3000),
    });
    return res.status === 401;
  } catch {
    return false;
  }
}

export async function middleware(request: NextRequest) {
  const isPublicRoute = request.nextUrl.pathname.startsWith('/api/') ||
                        request.nextUrl.pathname === '/login' ||
                        request.nextUrl.pathname === '/register' ||
                        request.nextUrl.pathname === '/reset-password';

  const sessionCookie = request.cookies.get("session")?.value;
  let isAuthenticated = false;

  if (sessionCookie) {
    try {
      const payload = await decrypt(sessionCookie);
      if (payload) isAuthenticated = true;
    } catch (err) {
      // Token is expired or invalid
    }
  }

  // If user is not authenticated and trying to access a private route (like the Diary app)
  if (!isAuthenticated && !isPublicRoute) {
    return NextResponse.redirect(new URL('/login', request.url))
  }

  // If user is authenticated and trying to access login/register, send them to app.
  // Unless their session was ended: they could never sign in again otherwise.
  if (isAuthenticated && isPublicRoute && !request.nextUrl.pathname.startsWith('/api/') && !(await wasEnded(sessionCookie!))) {
    return NextResponse.redirect(new URL('/', request.url))
  }

  return NextResponse.next()
}

export const config = {
  // Matcher ignores next API, static files, images, etc.
  matcher: ['/((?!_next/static|_next/image|favicon.ico|.*\\.png$).*)'],
}
