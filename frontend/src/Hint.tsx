/** A field's explanation, behind a mark that says there is one. Without
 * the mark the text is still there to be hovered, but nothing on the page
 * suggests hovering. */
export default function Hint({ text }: { text: string }) {
  return (
    <span className="hint" title={text}>
      ?
    </span>
  )
}
