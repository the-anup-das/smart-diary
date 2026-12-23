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
  it.each(["POST", "PUT", "PATCH", "DELETE"])("names the person of the page in a %s, and changes nothing else", async (method) => {
    const { calls, impl } = answering()
    await sendAs({ id: "A" }, vi.fn(), impl)("/api/x", { method, headers: { "Content-Type": "application/json" }, body: "{}" })
    expect(calls[0][0]).toBe("/api/x")
    expect(calls[0][1]).toEqual({ "content-type": "application/json", "x-diary-user": "A" })
    expect(calls[0][2]).toMatchObject({ method, body: "{}" })
  })

  it("leaves requests that only read as they are", async () => {
    const { calls, impl } = answering(401)
    const refused = vi.fn()
    await sendAs({ id: "A" }, refused, impl)("/api/x", { cache: "no-store" })
    await sendAs({ id: "A" }, refused, impl)("/api/x")
    expect(calls.map(([, headers]) => headers)).toEqual([{}, {}])
    expect(refused).not.toHaveBeenCalled()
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
    // The forms there are for people who are not signed in.
    .filter((file) => /\.tsx?$/.test(file) && !file.startsWith("components/auth/"))

  /** The arguments of every plain `fetch(...)`. */
  function calls(text: string): string[] {
    return [...text.matchAll(/\bfetch\(/g)].map(({ index }) => {
      let end = index + "fetch(".length
      for (let open = 1; open > 0 && end < text.length; end++) open += text[end] === "(" ? 1 : text[end] === ")" ? -1 : 0
      return text.slice(index, end)
    })
  }

  it("name their person in every request that changes something", () => {
    const plain = files.filter((file) => calls(readFileSync(join(source, file), "utf8")).some((call) => /\bmethod\b/.test(call)))
    expect(files.length).toBeGreaterThan(50)
    expect(plain).toEqual([])
  })
})
