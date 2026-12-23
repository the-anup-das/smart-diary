import { readFileSync } from "node:fs"
import { fileURLToPath } from "node:url"
import { describe, expect, it } from "vitest"

const config = readFileSync(fileURLToPath(new URL("../../next.config.ts", import.meta.url)), "utf8")

describe("the offline cache", () => {
  it.each(["/api/entries/by-date", "/api/entries/today", "/api/users/me", "/api/auth/"])(
    "never holds %s, which would be an old copy when the server is slow",
    (path) => {
      expect(config).toContain(`"${path}"`)
    },
  )
})
