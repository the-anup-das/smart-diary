import * as React from "react"

/**
 * What the server answers now. Raising `revision` asks again and at once stops showing the answer before it.
 * `now` is undefined while asking and null without an answer; `last` is the latest answer there was.
 */
export function useAnswer<T>(load: () => Promise<T | null>, revision: number): { now: T | null | undefined; last: T | null } {
  const [state, setState] = React.useState<{ revision: number | null; answer: T | null; last: T | null }>({ revision: null, answer: null, last: null })

  React.useEffect(() => {
    let outdated = false
    void load().then((answer) => {
      if (!outdated) setState(({ last }) => ({ revision, answer, last: answer ?? last }))
    })
    return () => {
      outdated = true
    }
  }, [load, revision])

  return { now: state.revision === revision ? state.answer : undefined, last: state.last }
}
