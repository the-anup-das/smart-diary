"use client"
import * as React from "react"
import { savers } from "@/lib/savers"

function leavePage() {
  // Loading takes a moment, and the page must not be read meanwhile.
  document.body.style.visibility = "hidden"
  // The address decides what comes next: the diary of whoever is signed in, or the sign-in page.
  const leave = () => window.location.assign("/")
  leave()
  // When the Back button has just brought the page back, Next.js restores its address too, which stops the first try.
  setTimeout(leave, 500)
}

/**
 * On every signed-in page: keeps saving unsaved diary text, and leaves the page when its person signs out or
 * someone else signs in.
 */
export function KeepSaving() {
  React.useEffect(() => {
    savers.start()
    return savers.watch(leavePage)
  }, [])
  return null
}
