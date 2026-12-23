"use client"
import * as React from "react"
import { savers } from "@/lib/savers"

/** Keeps saving unsaved diary text on every page, not only while the editor is open. */
export function KeepSaving() {
  React.useEffect(() => savers.start(), [])
  return null
}
