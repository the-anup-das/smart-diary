import { detailOf } from "./serverSettings"

export type Source = { id: string; date: string; displayDate: string; snippet: string }
export type AnswerStart = { conversation_id: string; sources: Source[] }

const NO_ANSWER = "No answer. Your question is still here; try again."
// A little longer than the proxy in next.config.ts waits. When that gives up in the middle of an answer, it does not
// close the connection to the browser.
const SILENT_FOR_MS = 16 * 60_000

/**
 * Asks the journal. The answer is one line of JSON and then its text, passed on whole each time some more has come.
 * It always ends: `error` is what to tell the person when there is no answer.
 */
export async function askJournal(
  question: { question: string; conversation_id: string | null; date: string },
  send: typeof fetch,
  { onStart, onText }: { onStart: (start: AnswerStart) => void; onText: (text: string) => void },
): Promise<{ error: string | null }> {
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  const heard = () => {
    clearTimeout(timer)
    timer = setTimeout(() => controller.abort(), SILENT_FOR_MS)
  }
  heard()
  try {
    const res = await send("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(question),
      signal: controller.signal,
    })
    if (res.status === 429) return { error: "You're chatting faster than the journal can think — give it a minute." }
    if (!res.ok || !res.body) return { error: detailOf(await res.json().catch(() => null)) ?? NO_ANSWER }

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let text = ""
    let started = false
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      heard()
      text += decoder.decode(value, { stream: true })
      if (!started) {
        const end = text.indexOf("\n")
        if (end < 0) continue
        onStart(JSON.parse(text.slice(0, end)))
        started = true
        text = text.slice(end + 1)
      }
      if (text) onText(text)
    }
    return { error: started && text.trim() ? null : NO_ANSWER }
  } catch {
    return { error: NO_ANSWER }
  } finally {
    clearTimeout(timer)
  }
}
