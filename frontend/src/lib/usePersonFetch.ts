import * as React from "react"
import type { Person } from "./currentUser"
import { sendAs } from "./sendAs"

/** Whose pages these are. SignedIn starts all of them again for another person. */
export const PersonContext = React.createContext<Person>({ id: null })

export const usePerson = () => React.useContext(PersonContext)

/** `fetch` for a page behind the sign-in, see sendAs. */
export function usePersonFetch(): typeof fetch {
  const person = usePerson()
  return React.useMemo(() => sendAs(person), [person])
}
