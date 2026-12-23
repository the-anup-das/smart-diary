import { fileURLToPath } from "node:url"
import { defineConfig } from "vitest/config"

// A fixed zone ahead of UTC on every machine, so a date built from UTC fails the tests.
// Set here, before the workers start, so they inherit it.
process.env.TZ = "Asia/Kolkata"

export default defineConfig({
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  test: { environment: "node" },
})
