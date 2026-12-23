import { describe, expect, it } from "vitest"
import { signIn } from "./signIn"

const UNREACHABLE = { error: "Could not reach the server. Try again." }
const answering = (body: string, status = 200) => {
  const calls: [string, unknown][] = []
  const impl = (async (url: string, init: RequestInit) => {
    calls.push([url, JSON.parse(init.body as string)])
    return new Response(body, { status })
  }) as unknown as typeof fetch
  return { calls, impl }
}

describe("signIn", () => {
  const person = { email: "ann@x.io", password: "secret1" }

  it("signs in, or creates an account, and says who it is", async () => {
    const { calls, impl } = answering('{"userId":"A"}')
    expect(await signIn("/api/auth/login", person, impl)).toEqual({ userId: "A" })
    expect(calls).toEqual([["/api/auth/login", person]])
    expect(await signIn("/api/auth/register", { ...person, name: "Ann" }, answering("{}", 201).impl)).toEqual({ userId: null })
  })

  it("passes on what the server has against it", async () => {
    expect(await signIn("/api/auth/login", person, answering('{"detail":"Invalid credentials"}', 401).impl)).toEqual({ error: "Invalid credentials" })
    expect(await signIn("/api/auth/login", person, answering('{"detail":[{"msg":"x"}]}', 422).impl)).toEqual({ error: "Authentication failed" })
  })

  it("says that the server cannot be reached, also when something in between answers for it", async () => {
    const down = (async () => {
      throw new TypeError("fetch failed")
    }) as unknown as typeof fetch
    expect(await signIn("/api/auth/login", person, down)).toEqual(UNREACHABLE)
    expect(await signIn("/api/auth/login", person, answering("Internal Server Error", 500).impl)).toEqual(UNREACHABLE)
    expect(await signIn("/api/auth/login", person, answering("<html>", 502).impl)).toEqual(UNREACHABLE)
  })
})
