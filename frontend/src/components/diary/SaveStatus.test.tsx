import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it } from "vitest"
import type { SaveState } from "@/lib/entrySaver"
import { SaveStatus } from "./SaveStatus"

const read = (state: SaveState | null) =>
  renderToStaticMarkup(<SaveStatus state={state} onRetry={() => {}} />).replace(/<[^>]+>/g, "|").replace(/\|+/g, "|")

describe("SaveStatus", () => {
  it("says nothing before there is something to say", () => expect(read(null)).toBe(""))

  it.each<[SaveState, string]>([
    [{ status: "saving" }, "|Saving…|"],
    [{ status: "saved", id: "e", version: 1, at: new Date(2026, 11, 24, 10, 42).getTime() }, "|Saved 10:42|"],
    [{ status: "failed", stored: true }, "|Not saved. Kept on this device.|Retry|"],
    [{ status: "failed", stored: false }, "|Not saved. Keep this page open.|Retry|"],
    [{ status: "failed", stored: true, tooLong: true }, "|Too long to save. Kept on this device.|"],
    [{ status: "failed", stored: false, tooLong: true }, "|Too long to save. Keep this page open.|"],
    [{ status: "unauthorized", stored: true }, "|Signed out. Your text is kept on this device.|Sign in|"],
    [{ status: "unauthorized", stored: false }, "|Not saved. Keep this page open.|Retry|"],
  ])("reads %o as %s", (state, text) => expect(read(state)).toBe(text))
})
