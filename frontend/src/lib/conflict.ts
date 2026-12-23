// A tag, allowing ">" inside a quoted attribute value.
const TAG = /<\/?[a-z](?:"[^"]*"|'[^']*'|[^'">])*>/gi
const SRC = /\ssrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))/i

/** The words and pictures of an entry, without its formatting. */
function comparable(html: string): string {
  return html
    .replace(TAG, (tag) => {
      if (!/^<img\b/i.test(tag)) return " "
      const src = SRC.exec(tag)
      return ` ${src?.[1] ?? src?.[2] ?? src?.[3] ?? ""} `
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
