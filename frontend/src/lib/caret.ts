/**
 * Where a caret belongs after the text around it was replaced: the place in `blocks` whose
 * surroundings match best, or null when nothing matches. Of equal places the last one wins,
 * because the writer's own text is put after the other version.
 */
export function findCaret(blocks: string[], before: string, after: string): { block: number; offset: number } | null {
  let best: { block: number; offset: number } | null = null
  let bestScore = 1
  blocks.forEach((text, block) => {
    for (let offset = 0; offset <= text.length; offset++) {
      let left = 0
      while (left < offset && left < before.length && text[offset - 1 - left] === before[before.length - 1 - left]) left++
      let right = 0
      while (offset + right < text.length && right < after.length && text[offset + right] === after[right]) right++
      if (left + right >= bestScore) {
        bestScore = left + right
        best = { block, offset }
      }
    }
  })
  return best
}
