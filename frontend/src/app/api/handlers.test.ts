import { readdirSync } from "node:fs"
import http from "node:http"
import type { AddressInfo } from "node:net"
import { NextRequest } from "next/server"
import { afterAll, beforeAll, expect, it, vi } from "vitest"

/**
 * A route handler runs instead of the rewrite in next.config.ts, which passes on everything. So each has to pass on
 * by itself whose page asks: without that the server answers for whoever is signed in by now.
 */
const HANDLERS = readdirSync(import.meta.dirname, { recursive: true, encoding: "utf8" }).filter((file) => /(^|[\\/])route\.[jt]sx?$/.test(file)).map((file) => file.replaceAll("\\", "/"))
const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]

const asked: (string | string[] | undefined)[] = []
const backend = http.createServer((req, res) => {
  asked.push(req.headers["x-diary-user"])
  req.resume()
  res.writeHead(200, { "Content-Type": "application/json" }).end("{}")
})
beforeAll(async () => {
  await new Promise<void>((ready) => backend.listen(0, "127.0.0.1", ready))
  vi.stubEnv("INTERNAL_BACKEND_URL", `http://127.0.0.1:${(backend.address() as AddressInfo).port}`)
})
afterAll(() => {
  vi.unstubAllEnvs()
  backend.close()
})

it.each(HANDLERS)("%s passes on whose page asks", async (file) => {
  const handler = await import(/* @vite-ignore */ `./${file}`)
  const methods = METHODS.filter((method) => handler[method])
  expect(methods.length).toBeGreaterThan(0)
  for (const method of methods) {
    asked.length = 0
    const body = method === "GET" ? undefined : "{}"
    const res = await handler[method](new NextRequest(`http://diary.test/api/${file}`, { method, headers: { cookie: "session=s", "X-Diary-User": "A" }, body }), { params: Promise.resolve({ id: "1" }) })
    await res.text()
    expect([method, asked]).toEqual([method, ["A"]])
  }
})
