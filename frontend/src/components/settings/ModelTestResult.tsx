import { type TestResult, testLine, testNote } from "@/lib/serverSettings"

/** How a connection test went, on one line, and what else the server says about it. */
export function ModelTestResult({ result }: { result: TestResult }) {
  const note = testNote(result)
  return (
    <div className="min-w-0 break-words text-xs fade-in" role="status">
      <p className={`font-medium ${result.ok ? "text-success" : "text-danger"}`}>{testLine(result)}</p>
      {note && <p className="mt-0.5 text-gray-500">{note}</p>}
    </div>
  )
}

/** The names the tested server offers, so that a wrong model name is easy to correct. */
export function ListedModels({ result }: { result: TestResult | null }) {
  const listed = result?.models_listed ?? []
  if (!result?.ok || listed.length === 0) return null
  return (
    <p className="text-[11px] text-gray-400 font-mono truncate" title={listed.join(", ")}>
      server lists: {listed.slice(0, 6).join(", ")}{listed.length > 6 ? ", …" : ""}
    </p>
  )
}
