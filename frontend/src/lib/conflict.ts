import { splitBlocks, TAG, unmatched } from "./blocks"

// Tags that can sit inside a word, so removing one must not split the word.
const INLINE = new Set(["strong", "b", "em", "i", "u", "s", "code", "a", "span", "mark", "sub", "sup", "label"])

function attribute(tag: string, name: string): string | undefined {
  const match = new RegExp(`\\s${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s"'>]+))`, "i").exec(tag)
  return match?.[1] ?? match?.[2] ?? match?.[3]
}

// Control characters cannot be typed into an entry, so a marked value never matches
// written text, or a longer value that starts the same way.
const marked = (value: string) => `\u0000${value}\u0001`

/** What an entry says: its words, pictures, link addresses and ticked boxes. */
function comparable(html: string): string {
  return html
    .replace(TAG, (tag) => {
      const name = /^<\/?([a-z][^\s/>]*)/i.exec(tag)![1].toLowerCase()
      if (name === "img") return ` ${marked(attribute(tag, "src") ?? "")} `
      const gap = INLINE.has(name) ? "" : " "
      const href = name === "a" ? attribute(tag, "href") : undefined
      if (href !== undefined) return marked(href)
      // Only a ticked box is marked, so an empty task list still counts as empty.
      return attribute(tag, "data-checked") === "true" ? `${gap}${marked("checked")}` : gap
    })
    .replace(/&nbsp;/g, " ")
    .replace(/\s+/g, " ")
    .trim()
}

// A rule or an empty paragraph says nothing, but must still line up with its own kind.
const blockKey = (block: string) => comparable(block) || /^<[^\s>]*/.exec(block)?.[0] || ""

/** The new part of a block that only continues `earlier`, or null when that is not certain. */
function continuation(block: string, earlier: string): string | null {
  const parts = (html: string) => /^(<(p|ul|ol)(?:\s[^>]*)?>)([\s\S]*)<\/\2>$/.exec(html)
  const now = parts(block)
  const before = parts(earlier)
  if (!now || !before || now[1] !== before[1]) return null

  if (now[2] === "p") {
    if (!now[3].startsWith(before[3])) return null
    const added = now[3].slice(before[3].length)
    // "tire" that became "tired" is a changed word, not an added one.
    const wordEnds = before[3] === "" || /(?:\s|&nbsp;)$/.test(before[3]) || /^(?:\s|&nbsp;|<br)/.test(added)
    return wordEnds ? `<p>${added.replace(/^(?:\s|&nbsp;|<br[^>]*>)+/, "")}</p>` : null
  }

  const items = splitBlocks(now[3])
  const earlierItems = splitBlocks(before[3])
  if (!earlierItems.every((item, i) => i < items.length && blockKey(item) === blockKey(items[i]))) return null
  return `${now[1]}${items.slice(earlierItems.length).join("")}</${now[2]}>`
}

/** The blocks only my text has, given the text both versions started from. */
function addedSince(common: string, mine: string[], theirs: string[]): string[] {
  const earlier = splitBlocks(common)
  const [mineKeys, theirKeys, earlierKeys] = [mine, theirs, earlier].map((blocks) => blocks.map(blockKey))
  const added = unmatched(mineKeys, earlierKeys)
  const addedByThem = unmatched(theirKeys, earlierKeys)
  const onlyMine = unmatched(added.map((i) => mineKeys[i]), addedByThem.map((i) => theirKeys[i])).map((i) => added[i])

  const last = mine.findLastIndex((block) => comparable(block) !== "")
  const changed = unmatched(earlierKeys, mineKeys).map((i) => earlier[i]).reverse()
  return onlyMine.map((i) => {
    if (i !== last) return mine[i]
    for (const block of changed) {
      const more = continuation(mine[i], block)
      if (more !== null) return more
    }
    return mine[i]
  })
}

/** Removes blocks without content from both ends. */
function trimBlank(blocks: string[]): string[] {
  const filled = (block: string) => comparable(block) !== ""
  return blocks.slice(Math.max(blocks.findIndex(filled), 0), blocks.findLastIndex(filled) + 1)
}

/**
 * Combines two versions of an entry without dropping anything written in either.
 *
 * `common` is the last text both versions had. With it, only what is new in mine is added to
 * theirs. A block is repeated rather than cut when it is not certain what is new in it.
 */
export function resolveConflict(
  mine: string,
  theirs: string,
  common?: string,
): { content: string; kind: "same" | "mine" | "theirs" | "both" } {
  const a = comparable(mine)
  const b = comparable(theirs)
  if (a === b) return { content: theirs, kind: "same" }
  if (common !== undefined) {
    const c = comparable(common)
    if (b === c) return { content: mine, kind: "mine" }
    if (a === c) return { content: theirs, kind: "theirs" }
  }
  // An empty side is a prefix of anything, so the other side wins.
  if (a.startsWith(b)) return { content: mine, kind: "mine" }
  if (b.startsWith(a)) return { content: theirs, kind: "theirs" }

  const mineBlocks = splitBlocks(mine)
  const theirBlocks = splitBlocks(theirs)
  let added: string[]
  if (common !== undefined) {
    added = addedSince(common, mineBlocks, theirBlocks)
  } else {
    // What both start and end with is on the page already.
    const most = Math.min(mineBlocks.length, theirBlocks.length)
    const [m, t] = [mineBlocks.map(blockKey), theirBlocks.map(blockKey)]
    let start = 0
    while (start < most && m[start] === t[start]) start++
    let end = 0
    while (end < most - start && m[m.length - 1 - end] === t[t.length - 1 - end]) end++
    if (trimBlank(theirBlocks.slice(start, t.length - end)).length === 0) return { content: mine, kind: "mine" }
    added = mineBlocks.slice(start, m.length - end)
  }
  const more = trimBlank(added).join("")
  return more ? { content: `${theirs}<hr>${more}`, kind: "both" } : { content: theirs, kind: "theirs" }
}
