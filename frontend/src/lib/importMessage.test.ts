import { describe, expect, it } from "vitest"
import { importMessage } from "./importMessage"

describe("importMessage", () => {
  it("counts what was imported", () => {
    expect(importMessage({ entries_imported: 3, loops_imported: 2 })).toBe("Successfully imported 3 entries and 2 open loops!")
    expect(
      importMessage({ entries_imported: 1, loops_imported: 0, calm_sessions_imported: 4, mind_logs_imported: 5, earlier_versions_imported: 0 }),
    ).toBe("Successfully imported 1 entries and 0 open loops, plus 4 reset sessions, 5 builder ticks!")
  })

  it("says where texts for days that already had an entry went", () => {
    expect(importMessage({ entries_imported: 7, loops_imported: 0, earlier_versions_imported: 6 })).toBe(
      "Successfully imported 7 entries and 0 open loops!\n\n" +
        "6 texts were added as earlier versions of days that already had an entry. Open a day in History to see them.",
    )
  })
})
