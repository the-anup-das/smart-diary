import { describe, expect, it } from "vitest"
import { simulate, type Setup } from "./savers.simulation"

/**
 * Random sequences, to find the combinations nobody thinks of. The seeds are the same on every
 * run, so a failure is caused by a change and not by luck. To try other sequences:
 *
 *   SIMULATION_START=1000000 SIMULATION_RUNS=5000 npx vitest run savers.fuzz
 *
 * When one fails, add its seed to FOUND_BEFORE, and write a test with the shortest sequence
 * that shows the cause in savers.test.ts or entrySaver.test.ts.
 */
const START = Number(process.env.SIMULATION_START ?? 0)
const RUNS = Number(process.env.SIMULATION_RUNS ?? 300)

type Case = { name: string; setup: Setup; neverRepeats?: boolean }

const CASES: Case[] = [
  { name: "one tab", setup: { middle: true }, neverRepeats: true },
  { name: "two tabs", setup: { tabsPerDevice: 2 } },
  { name: "two tabs, editing anywhere", setup: { tabsPerDevice: 2, middle: true } },
  { name: "two devices", setup: { devices: 2 }, neverRepeats: true },
  { name: "two devices, editing anywhere", setup: { devices: 2, middle: true } },
  { name: "two devices with two tabs, on new days", setup: { devices: 2, tabsPerDevice: 2, empty: true } },
  { name: "two accounts", setup: { accounts: true }, neverRepeats: true },
  { name: "two accounts, two tabs", setup: { accounts: true, tabsPerDevice: 2 } },
  { name: "two accounts and signing out", setup: { accounts: true, signOut: true }, neverRepeats: true },
  { name: "two accounts and signing out, two tabs", setup: { accounts: true, signOut: true, tabsPerDevice: 2 } },
  { name: "refused storage", setup: { refuse: true, middle: true } },
  { name: "refused storage, two tabs", setup: { refuse: true, tabsPerDevice: 2 } },
  { name: "an older server", setup: { devices: 2, olderServer: "always" } },
  { name: "a server that is sometimes older", setup: { devices: 2, olderServer: "sometimes" } },
  // May lose what `lostOnLeaving` describes, and nothing else.
  { name: "a server that is sometimes older, with a page from before", setup: { olderServer: "sometimes", olderPage: true } },
]

/**
 * Sequences that lost, repeated or misplaced words at some point, one for each cause. A change in
 * what the app asks the server for also changes what a seed plays. After one, take each fix out
 * and see whether its seed still fails; when it does not, look for another.
 */
const FOUND_BEFORE: { seed: number; setup: Setup; cause: string }[] = [
  { seed: 148758415, setup: { tabsPerDevice: 2 }, cause: "another tab's draft was put back and its text then taken for ours" },
  { seed: 51188416, setup: { tabsPerDevice: 2, middle: true }, cause: "a closed page followed a draft without its own text" },
  { seed: 858934335, setup: { tabsPerDevice: 2, middle: true }, cause: "a slow load brought an older version than the draft's" },
  { seed: 452547093, setup: { accounts: true }, cause: "a slow answer named the person who was signed in before" },
  { seed: 48733526, setup: { tabsPerDevice: 2 }, cause: "two tabs added the same words" },
  { seed: 80655015, setup: { devices: 2 }, cause: "a later version was compared with too old a text" },
  { seed: 18063239, setup: { olderServer: "sometimes", olderPage: true }, cause: "the server went back and forth while the page asked for nothing" },
]

/** Fails with the seed, what went wrong and everything that happened. */
async function check(seed: number, setup: Setup, neverRepeats: boolean) {
  const { lost, leaked, replaced, drafts, repeated, trace } = await simulate(seed, setup)
  const problems = { lost, leaked, replaced, drafts, repeated: neverRepeats ? repeated : [] }
  if (Object.values(problems).every((found) => found.length === 0)) return
  throw new Error([`seed ${seed}, setup ${JSON.stringify(setup)}`, JSON.stringify(problems, null, 2), ...trace].join("\n"))
}

describe("random sequences of typing, failing and leaving", () => {
  it.each(FOUND_BEFORE)("$seed: $cause", ({ seed, setup }) => check(seed, setup, true))

  it.each(CASES)(`lose nothing and misplace nothing: $name, ${RUNS} times`, async ({ setup, neverRepeats }) => {
    for (let i = 1; i <= RUNS; i++) await check(START + i * 7919, setup, neverRepeats ?? false)
  }, 60_000 + RUNS * 10)

  it("plays the same sequence for the same seed", async () => {
    const first = await simulate(1, { tabsPerDevice: 2 })
    expect(first.words).toBeGreaterThan(0)
    expect(await simulate(1, { tabsPerDevice: 2 })).toEqual(first)
  })
})
