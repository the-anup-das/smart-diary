import http from "node:http"
import type { AddressInfo } from "node:net"
import { NextRequest } from "next/server"
import { afterEach, describe, expect, it, vi } from "vitest"

let server: http.Server | undefined
afterEach(async () => {
  vi.unstubAllEnvs()
  vi.resetModules()
  server?.closeAllConnections()
  await new Promise((done) => (server ? server.close(done) : done(null)))
  server = undefined
})

/** The route in front of a backend that answers like this. */
async function ask(answer: http.RequestListener, signal?: AbortSignal) {
  server = http.createServer(answer)
  await new Promise<void>((ready) => server!.listen(0, "127.0.0.1", ready))
  return post((server.address() as AddressInfo).port, signal)
}
async function post(port: number, signal?: AbortSignal) {
  vi.stubEnv("INTERNAL_BACKEND_URL", `http://127.0.0.1:${port}`)
  const { POST } = await import("./route")
  const headers = { "Content-Type": "application/json", cookie: "session=s", "X-Diary-User": "A", "X-Forwarded-For": "10.0.0.7" }
  return POST(new NextRequest("http://diary.test/api/chat", { method: "POST", headers, body: '{"question":"ü"}', signal }))
}
const text = (value: Uint8Array | undefined) => new TextDecoder().decode(value)

describe("the way of a chat answer to the browser", () => {
  it("passes on the question with who asks, and the answer piece by piece", async () => {
    let more = () => {}
    let asked: unknown
    const res = await ask(async (req, out) => {
      const body = []
      for await (const chunk of req) body.push(chunk)
      asked = [req.method, req.url, Buffer.concat(body).toString(), req.headers.cookie, req.headers["x-diary-user"], req.headers["x-forwarded-for"]]
      out.writeHead(200, { "Content-Type": "text/plain; charset=utf-8" })
      out.write("one")
      more = () => out.end("two")
    })
    expect(asked).toEqual(["POST", "/api/chat", '{"question":"ü"}', "session=s", "A", "10.0.0.7"])
    expect([res.status, res.headers.get("content-type")]).toEqual([200, "text/plain; charset=utf-8"])
    const reader = res.body!.getReader()
    expect(text((await reader.read()).value)).toBe("one")
    more()
    expect(text((await reader.read()).value)).toBe("two")
    expect((await reader.read()).done).toBe(true)
  })

  it("breaks off when the backend does, so that nobody waits for the rest", async () => {
    const res = await ask((_req, out) => {
      out.writeHead(200)
      out.write("one")
      setTimeout(() => out.destroy(), 20)
    })
    await expect(res.text()).rejects.toThrow()
  })

  it("passes on a refusal, and says when there is no backend", async () => {
    const refused = await ask((_req, out) => out.writeHead(429, { "Content-Type": "application/json" }).end('{"detail":"Too many"}'))
    expect([refused.status, await refused.json()]).toEqual([429, { detail: "Too many" }])
    vi.resetModules()
    expect((await post(1)).status).toBe(502)
  })

  it("lets the backend stop when the person has left", async () => {
    const leave = new AbortController()
    let stopped: Promise<unknown> = Promise.resolve()
    const res = await ask((_req, out) => {
      stopped = new Promise((done) => out.on("close", done))
      out.writeHead(200)
      out.write("one")
    }, leave.signal)
    res.body!.getReader().read().catch(() => {})
    leave.abort()
    await stopped
  })
})
