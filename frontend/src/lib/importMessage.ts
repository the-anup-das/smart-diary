export type ImportResult = {
  entries_imported: number
  loops_imported: number
  calm_sessions_imported?: number
  focus_plans_imported?: number
  mind_logs_imported?: number
  earlier_versions_imported?: number
}

/** What the person is told after an archive was imported. */
export function importMessage(result: ImportResult): string {
  const extras = [
    result.calm_sessions_imported ? `${result.calm_sessions_imported} reset sessions` : "",
    result.focus_plans_imported ? `${result.focus_plans_imported} focus plans` : "",
    result.mind_logs_imported ? `${result.mind_logs_imported} builder ticks` : "",
  ].filter(Boolean)
  const imported = `Successfully imported ${result.entries_imported} entries and ${result.loops_imported} open loops${extras.length ? `, plus ${extras.join(", ")}` : ""}!`
  if (!result.earlier_versions_imported) return imported
  return `${imported}\n\n${result.earlier_versions_imported} texts were added as earlier versions of days that already had an entry. Open a day in History to see them.`
}
