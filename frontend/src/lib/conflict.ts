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

/** Whether `text` begins with all of `start`, ending where a word ends: "Not today" does not begin with "No". */
const startsWithText = (text: string, start: string) =>
  text.startsWith(start) && (start === "" || !/^[\p{L}\p{N}'’-]/u.test(text.slice(start.length)))

// A rule or an empty paragraph says nothing, but must still line up with its own kind.
const blockKey = (block: string) => comparable(block) || /^<[^\s>]*/.exec(block)?.[0] || ""

const pick = (blocks: string[], positions: number[]) => positions.map((i) => blocks[i])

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
  const mineKeys = mine.map(blockKey)
  const earlierKeys = earlier.map(blockKey)
  let addedByThem = pick(theirs, unmatched(theirs.map(blockKey), earlierKeys))
  const notInTheirs = (blocks: string[]) => {
    const theirKeys = addedByThem.map(blockKey)
    const keys = blocks.map(blockKey)
    // A block of theirs can stand for one of mine only.
    addedByThem = pick(addedByThem, unmatched(theirKeys, keys))
    return pick(blocks, unmatched(keys, theirKeys))
  }

  // Of a block that continues a common one, only the continuation is new. Each common block
  // counts once: a second block that starts like it was written anew.
  const changed = pick(earlier, unmatched(earlierKeys, mineKeys))
  const added = notInTheirs(pick(mine, unmatched(mineKeys, earlierKeys))).map((block) => {
    for (const [i, start] of changed.entries()) {
      const more = continuation(block, start)
      if (more === null) continue
      changed.splice(i, 1)
      return more
    }
    return block
  })
  return notInTheirs(added)
}

/** Whether every block of `part` stands in `whole`, in the same order, on its own or as the start of a longer one. */
function hasBlocks(whole: string[], part: string[]): boolean {
  const texts = part.map(comparable).filter((text) => text !== "")
  let found = 0
  for (const block of whole) if (found < texts.length && startsWithText(comparable(block), texts[found])) found++
  return found === texts.length
}

/** Removes blocks without content from both ends. */
function trimBlank(blocks: string[]): string[] {
  const filled = (block: string) => comparable(block) !== ""
  return blocks.slice(Math.max(blocks.findIndex(filled), 0), blocks.findLastIndex(filled) + 1)
}

/** Whether `text` holds everything that `part` says. */
export function includesText(text: string, part: string): boolean {
  const { kind } = resolveConflict(part, text)
  return kind === "same" || kind === "theirs"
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
  // An empty side starts anything, so the other side wins.
  if (startsWithText(a, b)) return { content: mine, kind: "mine" }
  if (startsWithText(b, a)) return { content: theirs, kind: "theirs" }

  const mineBlocks = splitBlocks(mine)
  const theirBlocks = splitBlocks(theirs)
  if (hasBlocks(theirBlocks, mineBlocks)) return { content: theirs, kind: "theirs" }
  let added: string[]
  if (common !== undefined) {
    added = addedSince(common, mineBlocks, theirBlocks)
  } else {
    if (hasBlocks(mineBlocks, theirBlocks)) return { content: mine, kind: "mine" }
    // What both start and end with is on the page already.
    const most = Math.min(mineBlocks.length, theirBlocks.length)
    const [m, t] = [mineBlocks.map(blockKey), theirBlocks.map(blockKey)]
    let start = 0
    while (start < most && m[start] === t[start]) start++
    let end = 0
    while (end < most - start && m[m.length - 1 - end] === t[t.length - 1 - end]) end++
    added = mineBlocks.slice(start, m.length - end)
  }
  const more = trimBlank(added).join("")
  return more ? { content: `${theirs}<hr>${more}`, kind: "both" } : { content: theirs, kind: "theirs" }
}
