/** Named in next.config.ts. */
export const OFFLINE_CACHE = "api-cache"

/** Holds when the pages were last deleted. The service worker reads it, see next.config.ts. */
export const CLEARED_CACHE = "api-cache-cleared"

/** The writer's own words, kept so that the editor can suggest them at once. */
export const VOCABULARY_KEY = "vocab_cache_v1"

/**
 * Deletes the pages kept for reading offline and the words the editor suggests. They are kept
 * without a name, so they have to go when a person signs out, another one signs in or an account
 * is deleted.
 */
export async function clearOfflineCache(): Promise<void> {
  try {
    localStorage.removeItem(VOCABULARY_KEY)
  } catch {
    // The browser refuses access to its storage.
  }
  try {
    // First, so that the service worker keeps no answer to a request from before.
    const cleared = await caches.open(CLEARED_CACHE)
    await cleared.put(`/${CLEARED_CACHE}`, new Response(`${Date.now()} ${Math.random()}`))
  } catch {
    // As below.
  }
  try {
    // Missing where the page is not served securely; nothing is kept there either.
    await globalThis.caches?.delete(OFFLINE_CACHE)
  } catch {
    // The browser refuses access to its storage.
  }
}

/**
 * Deletes what an old service worker kept of answers that fetchFresh asked for, which all have `fresh=` in their address.
 * The worker decides by a list of its own what to give up, so they have to go from there too.
 */
export async function dropFreshCopies(): Promise<void> {
  try {
    if (!(await globalThis.caches?.has(OFFLINE_CACHE))) return
    const cache = await caches.open(OFFLINE_CACHE)
    const copies = (await cache.keys()).filter(({ url }) => new URL(url).searchParams.has("fresh"))
    if (copies.length === 0) return
    await forgetEntries(copies.map(({ url }) => url)).catch(() => {})
    await Promise.all(copies.map((copy) => cache.delete(copy)))
  } catch {
    // The browser refuses access to its storage.
  }
}

/** Removes addresses from the list of the service worker's library (workbox-expiration, unchanged in all our versions). */
function forgetEntries(urls: string[]): Promise<void> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("workbox-expiration")
    // It does not exist. Created here it would lack the library's tables, and break the worker.
    request.onupgradeneeded = () => request.transaction!.abort()
    request.onerror = () => reject(request.error)
    request.onsuccess = () => {
      const db = request.result
      if (!db.objectStoreNames.contains("cache-entries")) {
        db.close()
        return resolve()
      }
      const transaction = db.transaction("cache-entries", "readwrite")
      const entries = transaction.objectStore("cache-entries")
      for (const url of urls) entries.delete(`${OFFLINE_CACHE}|${url}`)
      transaction.oncomplete = () => {
        db.close()
        resolve()
      }
      transaction.onabort = () => {
        db.close()
        reject(transaction.error)
      }
    }
  })
}
