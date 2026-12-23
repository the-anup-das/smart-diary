/** A tag, allowing ">" inside a quoted attribute value. */
export const TAG = /<\/?[a-z](?:"[^"]*"|'[^']*'|[^'">])*>/gi

const VOID = new Set(["br", "hr", "img", "input", "wbr", "source", "col", "area", "embed", "track"])

/** The top-level blocks of an entry, in order. Markup that is not balanced comes back in one piece. */
export function splitBlocks(html: string): string[] {
  const blocks: string[] = []
  const open: string[] = []
  let start = 0
  const cut = (end: number) => {
    if (html.slice(start, end).trim()) blocks.push(html.slice(start, end))
    start = end
  }
  for (const match of html.matchAll(TAG)) {
    const [tag] = match
    const name = /^<\/?([a-z][^\s/>]*)/i.exec(tag)![1].toLowerCase()
    const end = match.index + tag.length
    if (tag.startsWith("</")) {
      if (open.pop() !== name) return [html]
      if (open.length === 0) cut(end)
    } else {
      if (open.length === 0) cut(match.index)
      if (!VOID.has(name)) open.push(name)
      else if (open.length === 0) cut(end)
    }
  }
  if (open.length > 0) return [html]
  cut(html.length)
  return blocks
}

/** The positions in `a` left over when it is lined up with `b` as well as possible. */
export function unmatched(a: string[], b: string[]): number[] {
  let start = 0
  while (start < a.length && start < b.length && a[start] === b[start]) start++
  let end = 0
  while (end < Math.min(a.length, b.length) - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++
  const rows = a.length - start - end
  const columns = b.length - start - end

  // longest[i][j]: how many blocks can be matched from a[start + i] and b[start + j] on.
  const longest = Array.from({ length: rows + 1 }, () => new Uint32Array(columns + 1))
  for (let i = rows - 1; i >= 0; i--) {
    for (let j = columns - 1; j >= 0; j--) {
      longest[i][j] =
        a[start + i] === b[start + j] ? longest[i + 1][j + 1] + 1 : Math.max(longest[i + 1][j], longest[i][j + 1])
    }
  }

  const left: number[] = []
  for (let i = 0, j = 0; i < rows; ) {
    if (j < columns && a[start + i] === b[start + j]) {
      i++
      j++
    } else if (j < columns && longest[i][j + 1] >= longest[i + 1][j]) j++
    else left.push(start + i++)
  }
  return left
}
