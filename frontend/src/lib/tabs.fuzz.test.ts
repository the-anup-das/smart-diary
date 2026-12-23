import { describe, expect, it } from "vitest"
import { simulateTabs, type TabSetup } from "./tabs.simulation"

/**
 * Whatever two people do in the tabs of one browser: no tab shows a person's text once it was told that
 * somebody else or nobody is signed in, no text is lost except a deleted account's, none is stored for or saved
 * to another person, and the app never loads a window that holds the only copy of something.
 *
 *   SIMULATION_START=1000000 SIMULATION_RUNS=5000 npx vitest run tabs.fuzz
 *
 * SIMULATION_LONG=1 plays more of them than there is time for in every `npm test`.
 */
const START = Number(process.env.SIMULATION_START ?? 0)
const RUNS = Number(process.env.SIMULATION_RUNS ?? (process.env.SIMULATION_LONG ? 60 : 10))

const CASES: [string, TabSetup][] = []
for (const refuses of ["nothing", "drafts", "everything"] as const) {
  for (const offline of [false, true]) {
    for (const tabs of [2, 3] as const) {
      CASES.push([`${tabs} tabs, storage refuses ${refuses}${offline ? ", sometimes offline" : ""}`, { tabs, refuses, offline, pageMemory: tabs === 3 }])
    }
  }
}

async function check(seed: number, setup: TabSetup) {
  const { problems, trace } = await simulateTabs(seed, setup)
  if (problems.length > 0) throw new Error([`seed ${seed}, setup ${JSON.stringify(setup)}`, ...problems, ...trace].join("\n"))
}

describe("two people in the tabs of one browser", () => {
  it.each(CASES)(`never see or lose each other's text: %s, ${RUNS} times`, async (_, setup) => {
    for (let i = 1; i <= RUNS; i++) await check(START + i * 7919, setup)
  }, 60_000 + RUNS * 4000)

  it("play every step, and the same sequence for the same seed", async () => {
    const steps = new Set<string>()
    for (let i = 1; i <= 20; i++) for (const step of Object.keys((await simulateTabs(i, CASES.at(-1)![1])).steps)) steps.add(step)
    expect([...steps].sort()).toEqual(["Back", "delete account", "false 401", "import", "look at the tab", "network", "open the other page",
      "reload", "save", "saves", "session ended elsewhere", "sign in", "sign out", "type", "update"])
    expect(await simulateTabs(1, CASES[0][1])).toEqual(await simulateTabs(1, CASES[0][1]))
  }, 60_000)
})
