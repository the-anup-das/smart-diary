import { forgetUser, type Person } from "./currentUser"
import { savers } from "./savers"
import { sendAs } from "./sendAs"

/** What the person is asked first. */
export const deletionQuestion = (isOwner: boolean): string =>
  "Are you SURE you want to permanently delete your account and all entries? This action cannot be undone." +
  (isOwner
    ? "\n\nYou are the owner. The person who has been writing here the longest becomes the owner. If you are the last person, the saved API keys are deleted too."
    : "")

/**
 * Deletes the account whose pages these are and everything kept for it on this device. False when the server did
 * not do it. It refuses when someone else has signed in over this person meanwhile.
 */
export async function deleteAccount(person: Person): Promise<boolean> {
  const { id } = person
  if (id === null) return false
  try {
    const res = await sendAs(person)(`/api/users/me?user_id=${encodeURIComponent(id)}`, { method: "DELETE" })
    if (!res.ok) return false
  } catch {
    return false
  }
  await forgetUser(undefined, id)
  savers.signedOut()
  return true
}
