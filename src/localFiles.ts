import { api } from "./api";

export async function saveLocalFile(name: string, blob: Blob, requestId?: string) {
  const content = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1]);
    reader.onerror = () => reject(new Error("文件未能读取，请重试。"));
    reader.readAsDataURL(blob);
  });
  return api<{ id: string; name: string }>("/storage/exports", "POST", {
    name,
    mime: blob.type,
    content,
    ...(requestId ? { request_id: requestId } : {}),
  });
}

// Existing exporters already construct a Blob URL. Save it through the encrypted
// store rather than sending author content to the browser's Downloads directory.
export async function saveExportFromLink(link: HTMLAnchorElement) {
  try {
    if (!link.href.startsWith("blob:"))
      throw new Error("仅支持保存本次生成的本地文件。");
    const blob = await (await fetch(link.href)).blob();
    await saveLocalFile(link.download, blob);
    window.dispatchEvent(
      new CustomEvent("inkrealm-file-saved", {
        detail: `已加密保存「${link.download}」，可在资料柜中查看。`,
      }),
    );
  } catch (error) {
    window.dispatchEvent(
      new CustomEvent("inkrealm-file-saved", {
        detail: `保存失败：${String(error)}`,
      }),
    );
    throw error;
  }
}
