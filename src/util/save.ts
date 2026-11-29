// Save bytes as a file: native "save as" dialog in the Tauri app (download links don't work
// in the WebView), normal download in the browser. Returns the saved path (Tauri) or null.

export async function saveBytes(bytes: Uint8Array, fileName: string, mime = "application/octet-stream"): Promise<string | null> {
  if ("__TAURI_INTERNALS__" in window) {
    const { invoke } = await import("@tauri-apps/api/core");
    return await invoke<string | null>("save_file", bytes, { headers: { "x-filename": fileName } });
  }
  const url = URL.createObjectURL(new Blob([bytes as BlobPart], { type: mime }));
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
  return null;
}
