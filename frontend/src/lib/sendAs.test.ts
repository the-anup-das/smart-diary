import { readdirSync, readFileSync } from "node:fs"
import { join } from "node:path"
import { describe, expect, it, vi } from "vitest"
import { sendAs } from "./sendAs"

const answering = (status = 200) => {
  const calls: [string, Record<string, string>, RequestInit | undefined][] = []
  const impl = (async (url: string, init?: RequestInit) => {
    calls.push([url, Object.fromEntries(new Headers(init?.headers)), init])
    return new Response("{}", { status })
  }) as unknown as typeof fetch
  return { calls, impl }
}

describe("sendAs", () => {
  it.each(["GET", "POST", "PUT", "PATCH", "DELETE"])("names the person of the page in a %s, and changes nothing else", async (method) => {
    const { calls, impl } = answering()
    await sendAs({ id: "A" }, vi.fn(), impl)("/api/x", { method, headers: { "Content-Type": "application/json" }, cache: "no-store" })
    expect(calls[0][0]).toBe("/api/x")
    expect(calls[0][1]).toEqual({ "content-type": "application/json", "x-diary-user": "A" })
    expect(calls[0][2]).toMatchObject({ method, cache: "no-store" })
  })

  it("names them without any options as well", async () => {
    const { calls, impl } = answering()
    await sendAs({ id: "A" }, vi.fn(), impl)("/api/x")
    expect(calls[0][1]).toEqual({ "x-diary-user": "A" })
  })

  it("names nobody while it is not known whose page it is, and the person from then on", async () => {
    const person: { id: string | null } = { id: null }
    const { calls, impl } = answering()
    const send = sendAs(person, vi.fn(), impl)
    await send("/api/x", { method: "POST" })
    person.id = "A"
    await send("/api/x", { method: "POST" })
    expect(calls.map(([, headers]) => headers)).toEqual([{}, { "x-diary-user": "A" }])
  })

  it("says so when the server refuses the person, and still passes the answer on", async () => {
    const refused = vi.fn()
    expect((await sendAs({ id: "A" }, refused, answering(500).impl)("/api/x", { method: "POST" })).status).toBe(500)
    expect(refused).not.toHaveBeenCalled()
    expect((await sendAs({ id: "A" }, refused, answering(401).impl)("/api/x", { method: "POST" })).status).toBe(401)
    expect(refused).toHaveBeenCalledTimes(1)
  })
})

describe("the pages behind the sign-in", () => {
  const source = join(import.meta.dirname, "..")
  const files = ["app/(dashboard)", "components"].flatMap((dir) =>
    readdirSync(join(source, dir), { recursive: true, encoding: "utf8" }).map((file) => join(dir, file).replaceAll("\\", "/")))
    // Not the forms for people who are not signed in, nor the colours around every page.
    .filter((file) => /\.tsx?$/.test(file) && !file.startsWith("components/auth/") && file !== "components/MoodProvider.tsx")

  it("name their person in every request", () => {
    const plain = files.filter((file) => /\bfetch\(/.test(readFileSync(join(source, file), "utf8")))
    expect(files.length).toBeGreaterThan(50)
    expect(plain).toEqual([])
  })

  it("reach the backend through the rewrite, which passes on whose page asks", () => {
    // A route handler runs instead of the rewrite and has to pass on every header itself, as the one for chat does.
    const handlers = readdirSync(join(source, "app/api"), { recursive: true, encoding: "utf8" }).filter((file) => file.endsWith("route.ts"))
    expect(handlers.map((file) => file.replaceAll("\\", "/"))).toEqual(["chat/route.ts"])
  })
})
