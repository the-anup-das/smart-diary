import { describe, expect, it } from "vitest"
import { answered, currentAnswer, NOT_ASKED } from "./answer"

describe("currentAnswer", () => {
  const first = answered<string>(NOT_ASKED, 1, "one")

  it("is undefined until there is an answer", () => expect(currentAnswer(NOT_ASKED, 0)).toBeUndefined())

  it("stays while it is asked again, until the next one", () => {
    expect(currentAnswer(first, 0)).toBe("one")
    expect(currentAnswer(first, 1)).toBe("one")
    expect(currentAnswer(answered(first, 2, "two"), 1)).toBe("two")
  })

  it("goes at once when something changed after it", () => expect(currentAnswer(first, 2)).toBeUndefined())

  it("is null when the next request fails, and the last answer is still known", () => {
    const failed = answered(first, 2, null)
    expect(currentAnswer(failed, 1)).toBeNull()
    expect(failed.last).toBe("one")
  })
})
