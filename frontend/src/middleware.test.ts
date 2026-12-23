import { SignJWT } from "jose"
import { NextRequest } from "next/server"
import { afterEach, describe, expect, it, vi } from "vitest"
import { middleware } from "./middleware"

const secret = new TextEncoder().encode(process.env.JWT_SECRET || "super-secret-diary-key-you-should-change")
const token = () => new SignJWT({ userId: "A" }).setProtectedHeader({ alg: "HS256" }).setExpirationTime("7d").sign(secret)

/** Where a visit with a correctly signed session ends. `status` is the backend's answer about that session. */
async function visit(path: string, status: number | null) {
  const asked = vi.fn(async () => {
    if (status === null) throw new TypeError("fetch failed")
    return new Response("{}", { status })
  })
  vi.stubGlobal("fetch", asked)
  const res = await middleware(new NextRequest(`http://diary.test${path}`, { headers: { cookie: `session=${await token()}` } }))
  const to = res.headers.get("location")
  return { to: to && new URL(to).pathname, asked: asked.mock.calls.length }
}

afterEach(() => vi.unstubAllGlobals())

describe("someone whose session was ended on another device", () => {
  it.each(["/login", "/reset-password"])("can open %s", async (path) => {
    expect((await visit(path, 401)).to).toBeNull()
  })
})

describe("someone who is signed in", () => {
  it("is taken from the sign-in page to the diary", async () => {
    expect((await visit("/login", 200)).to).toBe("/")
  })

  it("is not taken for signed out when the backend cannot say", async () => {
    expect((await visit("/login", null)).to).toBe("/")
    expect((await visit("/login", 502)).to).toBe("/")
  })

  it("opens the diary without asking the backend", async () => {
    expect(await visit("/", 200)).toEqual({ to: null, asked: 0 })
    expect(await visit("/api/entries/today", 200)).toEqual({ to: null, asked: 0 })
  })
})
