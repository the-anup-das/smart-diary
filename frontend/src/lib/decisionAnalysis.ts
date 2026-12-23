import { fetchFresh } from "./fetcher"
import { sameValue } from "./preferences"
import { detailOf } from "./serverSettings"

export const ANALYSIS_FAILED = "The analysis did not work. Try again."

/** `raw` is an answer of the model that is no JSON. */
export type Analysis = { framework: string; data?: any; raw?: string }

/** The last three entries, for the model to know the writer by. */
async function recentEntries(fetchImpl: typeof fetch): Promise<string> {
  const res = await fetchImpl("/api/entries/history")
  const entries = res.ok ? ((await res.json()).entries?.slice(0, 3) ?? []) : []
  if (entries.length === 0) return "The user has not written any diary entries yet."
  return entries.map((e: any, i: number) => `Entry ${i + 1} (${e.date}): ${e.preview}`).join("\n\n")
}

/**
 * Has a decision analysed. The answer can get lost although the server stored the result, so without one the server
 * is asked for it once. `stored` is the result there was before.
 */
export async function analyseDecision(id: string, stored: unknown, fetchImpl: typeof fetch): Promise<Analysis | { error: string }> {
  let error = ANALYSIS_FAILED
  try {
    const context = await recentEntries(fetchImpl)
    const res = await fetchImpl(`/api/decisions/${id}/simulate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ context }),
    })
    const body = await res.json().catch(() => null)
    if (res.ok && body) return { framework: body.framework_used, ...parsed(body.analysis_result) }
    error = detailOf(body) ?? error
  } catch {
    // No answer.
  }
  const now = await fetchFresh<{ framework: string; analysis_result: unknown }>(`/api/decisions/${id}`, fetchImpl)
  if (now?.analysis_result && !sameValue(now.analysis_result, stored)) return { framework: now.framework, data: now.analysis_result }
  return { error }
}

function parsed(result: unknown): Pick<Analysis, "data" | "raw"> {
  if (typeof result !== "string") return { data: result }
  try {
    return { data: JSON.parse(result) }
  } catch {
    return { raw: result }
  }
}
