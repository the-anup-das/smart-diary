import type { Editor } from "@tiptap/react"
import { findCaret } from "@/lib/caret"

/** The editor's paragraphs, with the position each one's text starts at. */
function textblocks(editor: Editor): { start: number; text: string }[] {
  const blocks: { start: number; text: string }[] = []
  editor.state.doc.descendants((node, pos) => {
    // Every other leaf counts as one character, as it does in positions.
    if (node.isTextblock) blocks.push({ start: pos + 1, text: node.textBetween(0, node.content.size, "", "\ufffc") })
  })
  return blocks
}

/**
 * Replaces the text and keeps the caret where the writer left it. The change stays out of the
 * undo history, so undo cannot take away text that came from the server.
 */
export function showText(editor: Editor, html: string) {
  const { $from } = editor.state.selection
  const line = $from.parent.isTextblock ? $from.parent.textBetween(0, $from.parent.content.size, "", "\ufffc") : ""
  editor.chain().setMeta("addToHistory", false).setContent(html, { emitUpdate: false }).run()

  const blocks = textblocks(editor)
  const caret = findCaret(blocks.map((b) => b.text), line.slice(0, $from.parentOffset), line.slice($from.parentOffset))
  if (caret) editor.commands.setTextSelection(blocks[caret.block].start + caret.offset)
}
