import { type TestResult, testLine } from "@/lib/serverSettings"

/** How a connection test went, on one line. */
export function ModelTestResult({ result }: { result: TestResult }) {
  return (
    <p className={`min-w-0 break-words text-xs font-medium fade-in ${result.ok ? "text-success" : "text-danger"}`} role="status">
      {testLine(result)}
    </p>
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
