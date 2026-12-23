/** The calendar day in the reader's own time zone, as YYYY-MM-DD. */
export function localDay(now: Date = new Date()): string {
  const month = String(now.getMonth() + 1).padStart(2, "0")
  const day = String(now.getDate()).padStart(2, "0")
  return `${now.getFullYear()}-${month}-${day}`
}

const WRITING_PAUSE_MS = 30 * 60_000

/** Whether a page left open since an earlier day should move on to today. */
export function shouldOpenNewDay(page: {
  /** The date the page was opened with, if any. */
  entryDate: string | null
  /** The day the page writes to. */
  day: string
  lastTypedAt: number | null
  unsaved: boolean
  /** A recording or a reflection is running. */
  busy: boolean
  now: number
}): boolean {
  if (page.entryDate !== null || page.unsaved || page.busy) return false
  if (localDay(new Date(page.now)) === page.day) return false
  return page.lastTypedAt === null || page.now - page.lastTypedAt >= WRITING_PAUSE_MS
}
