/** `ready`: another version can be started. `waiting`: some text exists only in this window, which is not loaded again before that is over. */
export type UpdateState = "none" | "ready" | "updating" | "waiting"

type Worker = {
  addEventListener: (name: string, run: () => void) => void
  removeEventListener: (name: string, run: () => void) => void
  messageSkipWaiting: () => void
}

/**
 * Follows new versions of the service worker. The page is loaded again once another version is in charge, whether the
 * person started it or it took over by itself. `whenSafe`: see savers.
 */
export function followUpdates({ worker, whenSafe, reload, onState }: {
  worker: Worker
  whenSafe: (go: () => void) => Promise<boolean>
  reload: () => void
  onState: (state: UpdateState) => void
}) {
  const run = async (go: () => void) => {
    if (!(await whenSafe(go))) onState("waiting")
  }
  const onWaiting = () => onState("ready")
  const onControlling = () => void run(reload)
  worker.addEventListener("waiting", onWaiting)
  worker.addEventListener("controlling", onControlling)
  return {
    start: () => {
      onState("updating")
      return run(() => {
        onState("updating")
        worker.messageSkipWaiting()
      })
    },
    stop: () => {
      worker.removeEventListener("waiting", onWaiting)
      worker.removeEventListener("controlling", onControlling)
    },
  }
}
