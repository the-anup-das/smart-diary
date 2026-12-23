"use client"
import Link from "next/link"
import type { SaverEvent } from "@/lib/entrySaver"

export type SaveState = Exclude<SaverEvent, { status: "conflict" }>

/** Says whether the text on the page is saved. Empty until there is something to say. */
export function SaveStatus({ state, onRetry }: { state: SaveState | null; onRetry: () => void }) {
  if (!state) return null
  return (
    <div role="status" className="flex items-center space-x-2 text-sm text-gray-500 font-medium bg-black/5 dark:bg-white/5 px-4 py-1.5 rounded-full border border-black/10 dark:border-white/10">
      {state.status === "saving" ? (
        <>
          <span className="w-2 h-2 rounded-full bg-success animate-pulse shadow-[0_0_8px_rgba(16,185,129,0.8)]"></span>
          <span>Saving…</span>
        </>
      ) : state.status === "saved" ? (
        <span>Saved {new Date(state.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hourCycle: "h23" })}</span>
      ) : state.status === "unauthorized" && state.stored ? (
        <>
          <span className="text-orange-500 font-semibold">Signed out. Your text is kept on this device.</span>
          <Link href="/login" className="text-primary hover:underline whitespace-nowrap">Sign in</Link>
        </>
      ) : (
        <>
          <span className="text-orange-500 font-semibold">{state.stored ? "Not saved. Kept on this device." : "Not saved. Keep this page open."}</span>
          <button onClick={onRetry} className="text-primary hover:underline cursor-pointer">Retry</button>
        </>
      )}
    </div>
  )
}
