/** Save a Blob as a file through a temporary anchor — the one download path of the app. */

/** Attach, click, detach, then revoke the object URL on the next task.
 *  WHY: an anchor outside the document is ignored by some browsers (Firefox), and a URL
 *  revoked in the same task as the click can cancel the download before it starts (Safari). */
export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
