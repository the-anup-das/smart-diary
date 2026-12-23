import type { Person } from "./currentUser"
import { savers } from "./savers"

/** The server refuses a request that names somebody else than the person who is signed in. */
const PERSON_HEADER = "X-Diary-User"

/**
 * `fetch` for the pages of one person. Every request that can change something names them, as the person those pages
 * were opened for and not as whoever is signed in by now: otherwise a page that is out of date would change somebody
 * else's diary. When the server refuses, the page asks who is signed in, and gives way if it is another person.
 */
export function sendAs(person: Person, refused: () => void = savers.refused, fetchImpl: typeof fetch = (...args) => fetch(...args)): typeof fetch {
  return async (input, init) => {
    if ((init?.method ?? "GET") === "GET") return fetchImpl(input, init)
    const headers = new Headers(init?.headers)
    if (person.id !== null) headers.set(PERSON_HEADER, person.id)
    const res = await fetchImpl(input, { ...init, headers })
    if (res.status === 401) refused()
    return res
  }
}
