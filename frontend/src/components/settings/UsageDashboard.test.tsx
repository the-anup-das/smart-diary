import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it } from "vitest"
import { CostCard } from "./UsageDashboard"

const read = (stats: Parameters<typeof CostCard>[0]["stats"]) =>
  renderToStaticMarkup(<CostCard stats={stats} />).replace(/<[^>]+>/g, "|").replace(/\|+/g, "|")

describe("the cost on the usage page", () => {
  it("is not given without prices, and the server says why", () => {
    const note = "No prices are saved for this model, so no estimate is shown."
    expect(read({ cost_known: false, estimated_cost_usd: null, cost_note: note })).toBe(`|Estimated Cost|No estimate|${note}|`)
  })

  it("is given with where the prices come from", () => {
    const note = "Estimated from the prices saved in Server settings, for cloud tokens only."
    expect(read({ cost_known: true, estimated_cost_usd: 6, cost_note: note })).toBe(`|Estimated Cost|$6.0000|${note}|`)
  })

  it("is shown as before by a server that does not say whether it is known", () => {
    expect(read({ estimated_cost_usd: 0.75, cost_note: "estimated at cloud list prices" })).toContain("|$0.7500|")
  })
})
