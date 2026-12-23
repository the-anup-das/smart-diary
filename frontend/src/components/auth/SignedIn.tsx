"use client"
import * as React from "react"
import { flushSync } from "react-dom"
import { mutate } from "swr"
import { SignInForm } from "@/components/auth/SignInForm"
import { rememberedUser, type Person } from "@/lib/currentUser"
import { savers, type Shown } from "@/lib/savers"
import { PersonContext } from "@/lib/usePersonFetch"

const cover = () => void (document.body.style.visibility = "hidden")
const uncover = () => void (document.body.style.visibility = "")

let again: ReturnType<typeof setTimeout> | undefined

/** The sign-in page sends whoever is signed in on to their diary. */
function load() {
  // Loading takes a moment, and the page must not be read meanwhile.
  cover()
  const leave = () => window.location.assign("/login")
  leave()
  // When the Back button has just brought the page back, Next.js restores its address too, which stops the first try.
  clearTimeout(again)
  again = setTimeout(leave, 500)
}

const wasLoadedByBack = () =>
  (performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined)?.type === "back_forward"

/**
 * In place of the pages while nobody is known to be signed in and the server does not answer. Whoever reads it may be
 * someone else, so it says nothing about the text. Usually the answer comes at once, and then nothing is shown.
 */
function KeptText() {
  const [isLate, setIsLate] = React.useState(false)
  React.useEffect(() => {
    const timer = setTimeout(() => setIsLate(true), 1000)
    return () => clearTimeout(timer)
  }, [])
  return (
    <div role="status" className="flex h-screen w-full items-center justify-center p-6 text-center text-sm text-gray-600 dark:text-gray-400">
      {isLate && "Some text is kept in this window. Connect to sign in again."}
    </div>
  )
}

/**
 * Around every page behind the sign-in: keeps saving unsaved diary text, and takes the page away when its person
 * signs out, their session ends or someone else signs in. While the window holds the only copy of some text it
 * is not loaded again. Someone else's diary or the sign-in form then takes the place of the page, without the
 * router: Next.js loads the whole window when it cannot reach the server.
 */
export function SignedIn({ children }: { children: React.ReactNode }) {
  const [{ what, turn, person }, setShown] = React.useState<{ what: Shown; turn: number; person: Person }>(() => ({ what: "diary", turn: 0, person: { id: rememberedUser() } }))
  // For whom the pages are started first: known before they ask for anything.
  const firstRef = React.useRef(person)
  React.useEffect(() => {
    savers.start()
    const show = (what: Shown, person: Person) => {
      // Answers the window still holds are the previous person's. Before the next page can ask for its own.
      void mutate(() => true, undefined, { revalidate: false })
      flushSync(() => setShown(({ turn }) => ({ what, turn: turn + 1, person })))
      clearTimeout(again)
      uncover()
    }
    const stop = savers.watch({ cover, uncover, show, load }, { cameBack: wasLoadedByBack(), person: firstRef.current })
    return () => {
      stop()
      uncover()
    }
  }, [])
  if (what === "nothing") return <KeptText />
  if (what === "signIn") return <SignInForm onSignedIn={savers.check} />
  // Another key starts every page again, so that none keeps what it showed before.
  return <PersonContext key={turn} value={person}>{children}</PersonContext>
}
