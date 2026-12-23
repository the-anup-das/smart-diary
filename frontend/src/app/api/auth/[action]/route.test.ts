import { NextRequest } from "next/server"
import { afterEach, describe, expect, it, vi } from "vitest"
import { GET, POST } from "./route"

type Sent = { url: string; init: RequestInit }

function backend(answer: () => Response) {
  const sent: Sent[] = []
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => (sent.push({ url, init }), answer()))
  return sent
}
const call = (handler: typeof GET, action: string, init: ConstructorParameters<typeof NextRequest>[1] = {}) =>
  handler(new NextRequest("http://diary.test/api/auth/x", init), { params: Promise.resolve({ action }) })
const headersOf = ({ init }: Sent) => new Headers(init.headers)

afterEach(() => vi.unstubAllGlobals())

describe("the way to the backend's sign-in addresses", () => {
  it("passes a GET on with its answer", async () => {
    const sent = backend(() => Response.json({ registration_open: false }))
    const res = await call(GET, "options")
    expect(sent[0].init.method).toBe("GET")
    expect(new URL(sent[0].url).pathname).toBe("/api/auth/options")
    expect(headersOf(sent[0]).has("cookie")).toBe(false)
    expect([res.status, await res.json()]).toEqual([200, { registration_open: false }])
  })

  it("passes on the session, and no other cookie", async () => {
    const sent = backend(() => Response.json({ success: true }))
    await call(POST, "logout-all", { method: "POST", headers: { cookie: "theme=dark; session=abc.def-1_2; other=1" } })
    expect(sent[0].init.method).toBe("POST")
    expect(headersOf(sent[0]).get("cookie")).toBe("session=abc.def-1_2")
    // A redirect could lead the session to another host.
    expect(sent[0].init.redirect).toBe("manual")
  })

  it("passes on the body, the status and every cookie the backend sets", async () => {
    const sent = backend(() => {
      const res = Response.json({ detail: "Sign-up is closed on this Notebook." }, { status: 403 })
      res.headers.append("set-cookie", 'session=""; Max-Age=0; Path=/')
      res.headers.append("set-cookie", "other=1; Expires=Wed, 23 Dec 2026 10:00:00 GMT")
      return res
    })
    const res = await call(POST, "register", { method: "POST", body: '{"email":"a@x.io"}' })
    expect(sent[0].init.body).toBe('{"email":"a@x.io"}')
    expect(res.status).toBe(403)
    expect(await res.json()).toEqual({ detail: "Sign-up is closed on this Notebook." })
    expect(res.headers.getSetCookie()).toEqual([
      'session=""; Max-Age=0; Path=/',
      "other=1; Expires=Wed, 23 Dec 2026 10:00:00 GMT",
    ])
  })

  it("cannot be led to another address of the backend", async () => {
    const sent = backend(() => Response.json({}))
    await call(POST, "../users/me", { method: "POST" })
    expect(new URL(sent[0].url).pathname).toBe("/api/auth/..%2Fusers%2Fme")
  })

  it("says so when the backend cannot be reached", async () => {
    vi.stubGlobal("fetch", async () => Promise.reject(new TypeError("fetch failed")))
    expect((await call(GET, "options")).status).toBe(502)
  })
})
