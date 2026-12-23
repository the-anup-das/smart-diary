export type ImportResult = {
  entries_imported: number
  loops_imported: number
  calm_sessions_imported?: number
  focus_plans_imported?: number
  mind_logs_imported?: number
  earlier_versions_imported?: number
}

const AI_CHOICE = ["ai_mode", "local_llm_fallback", "local_llm_base_url", "local_llm_model"]

/** Whether an archive says which AI model its writer had chosen. The server leaves that out. */
function hasAIChoice(archive: unknown): boolean {
  const preferences = (archive as { preferences?: Record<string, unknown> | null } | null | undefined)?.preferences
  return AI_CHOICE.some((key) => (preferences?.[key] ?? "") !== "")
}

/** What the person is told after `archive` was imported. */
export function importMessage(result: ImportResult, archive?: unknown): string {
  const extras = [
    result.calm_sessions_imported ? `${result.calm_sessions_imported} reset sessions` : "",
    result.focus_plans_imported ? `${result.focus_plans_imported} focus plans` : "",
    result.mind_logs_imported ? `${result.mind_logs_imported} builder ticks` : "",
  ].filter(Boolean)
  const imported = `Successfully imported ${result.entries_imported} entries and ${result.loops_imported} open loops${extras.length ? `, plus ${extras.join(", ")}` : ""}!`
  return [
    imported,
    result.earlier_versions_imported
      ? `${result.earlier_versions_imported} texts were added as earlier versions of days that already had an entry. Open a day in History to see them.`
      : "",
    hasAIChoice(archive) ? "Your choice of AI model was not changed." : "",
  ].filter(Boolean).join("\n\n")
}
