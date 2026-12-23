import { describe, expect, it, vi } from "vitest"
import { followUpdates, type UpdateState } from "./appUpdate"

const tick = () => new Promise((resolve) => setTimeout(resolve, 0))

/** A window with unsaved text while `holds`, and a service worker. */
function open({ holds = false } = {}) {
  const listeners = new Map<string, () => void>()
  const worker = {
    addEventListener: (name: string, run: () => void) => void listeners.set(name, run),
    removeEventListener: (name: string) => void listeners.delete(name),
    messageSkipWaiting: vi.fn(),
  }
  const states: UpdateState[] = []
  const reload = vi.fn()
  let waits: (() => void) | null = null
  const whenSafe = async (go: () => void) => {
    if (holds) waits = go
    else go()
    return !holds
  }
  const updates = followUpdates({ worker, whenSafe, reload, onState: (state) => states.push(state) })
  return { listeners, worker, states, reload, updates, saved: () => waits!() }
}

describe("a new version of the app", () => {
  it("is offered, and starts when the person says so", async () => {
    const app = open()
    app.listeners.get("waiting")!()
    expect(app.states).toEqual(["ready"])
    await app.updates.start()
    expect(app.worker.messageSkipWaiting).toHaveBeenCalledTimes(1)
    expect(app.states.at(-1)).toBe("updating")
    app.listeners.get("controlling")!()
    expect(app.reload).toHaveBeenCalledTimes(1)
  })

  it("says that it waits for unsaved text after the button", async () => {
    const app = open({ holds: true })
    app.listeners.get("waiting")!()
    await app.updates.start()
    expect(app.states.at(-1)).toBe("waiting")
    expect(app.worker.messageSkipWaiting).not.toHaveBeenCalled()
    app.saved()
    expect(app.states.at(-1)).toBe("updating")
    expect(app.worker.messageSkipWaiting).toHaveBeenCalledTimes(1)
  })

  it("says so too when it took over by itself", async () => {
    const app = open({ holds: true })
    app.listeners.get("controlling")!()
    await tick()
    expect(app.states).toEqual(["waiting"])
    expect(app.reload).not.toHaveBeenCalled()
    app.saved()
    expect(app.reload).toHaveBeenCalledTimes(1)
  })

  it("says nothing when it takes over with nothing unsaved", async () => {
    const app = open()
    app.listeners.get("controlling")!()
    await tick()
    expect(app.states).toEqual([])
    expect(app.reload).toHaveBeenCalledTimes(1)
  })

  it("is not listened for any more once the page is gone", () => {
    const app = open()
    app.updates.stop()
    expect(app.listeners.size).toBe(0)
  })
})
