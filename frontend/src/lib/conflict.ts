// A tag, allowing ">" inside a quoted attribute value.
const TAG = /<\/?[a-z](?:"[^"]*"|'[^']*'|[^'">])*>/gi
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

/** Combines two versions of an entry without dropping anything written in either. */
export function resolveConflict(
  mine: string,
  theirs: string,
): { content: string; kind: "same" | "mine" | "theirs" | "both" } {
  const a = comparable(mine)
  const b = comparable(theirs)
  if (a === b) return { content: theirs, kind: "same" }
  // An empty side is a prefix of anything, so the other side wins.
  if (a.startsWith(b)) return { content: mine, kind: "mine" }
  if (b.startsWith(a)) return { content: theirs, kind: "theirs" }
  return { content: `${theirs}<hr>${mine}`, kind: "both" }
}
