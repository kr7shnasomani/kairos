/** Lets a long address wrap after the @ instead of mid-word. */
export function breakAfterAt(text: string) {
  const at = text.indexOf("@");
  return at > 0 ? <>{text.slice(0, at + 1)}<wbr />{text.slice(at + 1)}</> : text;
}
