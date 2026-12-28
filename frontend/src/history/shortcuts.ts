export function historyShortcut(event: Pick<KeyboardEvent, "key" | "ctrlKey" | "metaKey" | "shiftKey" | "altKey" | "isComposing" | "target" | "defaultPrevented">, dialogOpen: boolean, platform = typeof navigator === "undefined" ? "" : navigator.platform): "undo" | "redo" | null {
  if (dialogOpen || event.defaultPrevented || event.isComposing || event.altKey || (!event.ctrlKey && !event.metaKey)) return null;
  const target = event.target as HTMLElement | null;
  if (target?.closest?.("input, textarea, select, [contenteditable]:not([contenteditable='false']), [role='textbox']")) return null;
  if (event.key.toLowerCase() === "z") return event.shiftKey ? "redo" : "undo";
  if (event.key.toLowerCase() === "y" && event.ctrlKey && !event.metaKey && !event.shiftKey && !/Mac|iPhone|iPad/.test(platform)) return "redo";
  return null;
}
