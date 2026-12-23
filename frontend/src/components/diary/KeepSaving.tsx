"use client"
import * as React from "react"
import { useRouter } from "next/navigation"
import { mutate } from "swr"
import { savers } from "@/lib/savers"

const cover = () => void (document.body.style.visibility = "hidden")
const uncover = () => void (document.body.style.visibility = "")

/** The sign-in page sends whoever is signed in on to their diary. */
function loadSignIn() {
  // Loading takes a moment, and the page must not be read meanwhile.
  cover()
  const leave = () => window.location.assign("/login")
  leave()
  // When the Back button has just brought the page back, Next.js restores its address too, which stops the first try.
  setTimeout(leave, 500)
}

const wasLoadedByBack = () =>
  (performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined)?.type === "back_forward"

/**
 * On every signed-in page: keeps saving unsaved diary text, and leaves the page when its person signs out,
 * their session ends or someone else signs in.
 */
export function KeepSaving() {
  const router = useRouter()
  React.useEffect(() => {
    savers.start()
    const leave = ({ keepWindow }: { keepWindow: boolean }) => {
      if (!keepWindow) return loadSignIn()
      // Answers this window holds would show again on the way back.
      void mutate(() => true, undefined, { revalidate: false })
      router.replace("/login")
    }
    const stop = savers.watch({ cover, uncover, leave }, { cameBack: wasLoadedByBack() })
    return () => {
      stop()
      uncover()
    }
  }, [router])
  return null
}
