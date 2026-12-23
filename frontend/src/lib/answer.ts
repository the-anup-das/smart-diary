/** The answers to a question that is asked in numbered rounds. Null is a request that failed. */
export type Asked<T> = { round: number; answer: T | null; last: T | null }

export const NOT_ASKED: Asked<never> = { round: -1, answer: null, last: null }

/** `last` is the latest answer there was, also when a later request failed. */
export const answered = <T>(before: Asked<T>, round: number, answer: T | null): Asked<T> => ({ round, answer, last: answer ?? before.last })

/**
 * The answer that may be shown: undefined while there is none that was asked for in or after round `changedIn`, the
 * round of the last known change. A newer request does not take it away until it is answered, or fails: then null.
 */
export const currentAnswer = <T>(asked: Asked<T>, changedIn: number): T | null | undefined => (asked.round < changedIn ? undefined : asked.answer)
