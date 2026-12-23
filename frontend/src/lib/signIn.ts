export const UNREACHABLE = "Could not reach the server. Try again."

/** Signs in or creates an account. `userId` is null when the server did not say who it is. */
export async function signIn(
  address: "/api/auth/login" | "/api/auth/register",
  person: { email: string; password: string; name?: string },
  fetchImpl: typeof fetch = fetch,
): Promise<{ userId: string | null } | { error: string }> {
  try {
    const res = await fetchImpl(address, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(person),
    })
    const data = await res.json().catch(() => null)
    if (res.ok) return { userId: typeof data?.userId === "string" ? data.userId : null }
    // Not from our server, but from something in between that cannot reach it.
    if (data === null) return { error: UNREACHABLE }
    return { error: typeof data.detail === "string" ? data.detail : "Authentication failed" }
  } catch {
    return { error: UNREACHABLE }
  }
}
