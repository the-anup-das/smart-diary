import { forgetUser, rememberedUser } from "./currentUser"
import { savers } from "./savers"

/**
 * Deletes the account this window shows and everything kept for it on this device. False when the server did
 * not do it. It refuses when someone else has signed in over this person meanwhile.
 */
export async function deleteAccount(): Promise<boolean> {
  const id = rememberedUser()
  if (id === null) return false
  try {
    const res = await fetch(`/api/users/me?user_id=${encodeURIComponent(id)}`, { method: "DELETE" })
    if (!res.ok) return false
  } catch {
    return false
  }
  await forgetUser(undefined, id)
  savers.signedOut()
  return true
}
