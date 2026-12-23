/** A time from the server: UTC, written without an offset. */
export function serverTime(iso: string): Date {
  return new Date(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(iso) ? iso : `${iso}Z`)
}

/** When an earlier version was kept, in the reader's own date and time. */
export function savedAtLabel(iso: string): string {
  return serverTime(iso).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  })
}

/** The preview and word count of an entry, counted as the history list counts them on the server. */
export function entrySummary(content: string): { preview: string; wordCount: number } {
  const text = content.replace(/<[^>]*>?/g, "")
  return { preview: text.slice(0, 200).trim(), wordCount: (text.match(/[a-zA-Z]{2,}/g) ?? []).length }
}
