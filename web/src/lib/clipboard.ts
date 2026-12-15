/*
 * Clipboard helpers for secrets. A secret is only fetched when the browser can
 * actually take it, so a blocked clipboard does not cost a (logged,
 * rate-limited) vault read for nothing.
 */

export class ClipboardBlocked extends Error {
  constructor(reason: "unsupported" | "denied") {
    super(reason);
    this.name = "ClipboardBlocked";
  }
}

type PermState = "granted" | "prompt" | "denied" | "unknown";

async function clipboardWritePermission(): Promise<PermState> {
  try {
    const status = await navigator.permissions.query({ name: "clipboard-write" as PermissionName });
    return status.state;
  } catch {
    // Safari/Firefox do not expose this permission name.
    return "unknown";
  }
}

/**
 * Fetch a secret with `load` and put it on the clipboard. The value is never
 * returned to the caller, stored, or rendered.
 */
export async function copySecretToClipboard(load: () => Promise<string>): Promise<void> {
  if (!window.isSecureContext || !navigator.clipboard?.writeText) throw new ClipboardBlocked("unsupported");
  const perm = await clipboardWritePermission();
  if (perm === "denied") throw new ClipboardBlocked("denied");
  if (perm === "unknown" && typeof ClipboardItem !== "undefined" && navigator.clipboard.write) {
    // Safari needs the write to start inside the click; the data arrives later.
    const blob = load().then((text) => new Blob([text], { type: "text/plain" }));
    await navigator.clipboard.write([new ClipboardItem({ "text/plain": blob })]);
    return;
  }
  const text = await load();
  await navigator.clipboard.writeText(text);
}
