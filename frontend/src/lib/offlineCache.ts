/** Named in next.config.ts. */
export const OFFLINE_CACHE = "api-cache"

/**
 * Deletes the pages kept for reading offline. The cache knows them by address only, not whose
 * they are, so they have to go when another person signs in or an account is deleted.
 */
export async function clearOfflineCache(): Promise<void> {
  try {
    // Missing where the page is not served securely; nothing is kept there either.
    await globalThis.caches?.delete(OFFLINE_CACHE)
  } catch {
    // The browser refuses access to its storage.
  }
}
