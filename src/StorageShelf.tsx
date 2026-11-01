import { useEffect, useRef, useState } from "react";
import { FolderLock, X } from "lucide-react";
import { api } from "./api";
import PlainError from "./PlainError";

type SavedFile = {
  id: string;
  name: string;
  mime: string;
  size: number;
  created_at: number;
  content?: string;
};

export default function StorageShelf() {
  const [open, setOpen] = useState(false);
  const [files, setFiles] = useState<SavedFile[]>([]);
  const [selected, setSelected] = useState<SavedFile>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const dialog = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    const focusable = () =>
      Array.from(
        dialog.current?.querySelectorAll<HTMLElement>(
          'button:not(:disabled),a[href],input:not(:disabled),[tabindex="0"]',
        ) ?? [],
      );
    focusable()[0]?.focus();
    const trap = (event: KeyboardEvent) => {
      if (event.isComposing) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopImmediatePropagation();
        setOpen(false);
      }
      if (event.key === "Tab") {
        const items = focusable();
        const first = items[0],
          last = items.at(-1);
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }
    };
    document.addEventListener("keydown", trap, true);
    return () => {
      document.removeEventListener("keydown", trap, true);
      previous?.focus();
    };
  }, [open]);
  useEffect(() => {
    const saved = (event: Event) =>
      setNotice((event as CustomEvent<string>).detail);
    window.addEventListener("inkrealm-file-saved", saved);
    return () => window.removeEventListener("inkrealm-file-saved", saved);
  }, []);
  async function load() {
    setOpen(true);
    setError("");
    setBusy(true);
    try {
      setFiles(await api<SavedFile[]>("/storage/exports"));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function view(id: string) {
    setError("");
    setBusy(true);
    try {
      setSelected(await api<SavedFile>(`/storage/exports/${id}`));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  const image = selected?.mime.startsWith("image/");
  let text = "";
  if (selected?.content && !image) {
    try {
      text = new TextDecoder().decode(
        Uint8Array.from(atob(selected.content), (c) => c.charCodeAt(0)),
      );
    } catch {
      text = "此文件无法作为文本显示。";
    }
  }
  return (
    <>
      <div className="storage-launcher">
        {notice && (
          <div role="status" className="storage-toast">
            <span>{notice}</span>
            <button aria-label="关闭保存提示" onClick={() => setNotice("")}>
              <X size={16} />
            </button>
          </div>
        )}
        <button className="outline" disabled={busy} onClick={() => void load()}>
          <FolderLock size={18} />
          资料柜
        </button>
      </div>
      {open && (
        <div className="modal-scrim">
          <section
            ref={dialog}
            className="dialog storage-shelf"
            role="dialog"
            aria-modal="true"
            aria-labelledby="storage-shelf-title"
          >
            <button
              className="dialog-close icon-button"
              aria-label="关闭资料柜"
              onClick={() => setOpen(false)}
            >
              <X size={20} />
            </button>
            <span className="eyebrow">已保存的内容</span>
            <h2 id="storage-shelf-title">资料柜</h2>
            <p className="muted">
              各页面保存的文稿、图表和报告都在这里加密存放。作品正文、历次版本及设定可在创作室中查看和编辑。
            </p>
            {error && <PlainError error={error} />}
            <div className="storage-shelf-grid">
              <nav aria-label="已保存文件">
                {busy && <p role="status">正在读取…</p>}
                {!busy && !files.length && (
                  <p>
                    还没有保存的文件。在创作室中保存报告或图表后，会出现在这里。
                  </p>
                )}
                {files.map((file) => (
                  <button
                    key={file.id}
                    disabled={busy}
                    aria-current={selected?.id === file.id}
                    onClick={() => void view(file.id)}
                  >
                    <strong>{file.name}</strong>
                    <small>
                      {new Date(file.created_at * 1000).toLocaleString()} ·{" "}
                      {Math.ceil(file.size / 1024)} KB
                    </small>
                  </button>
                ))}
              </nav>
              <article aria-label="文件预览">
                {selected ? (
                  <>
                    <h3>{selected.name}</h3>
                    {image ? (
                      <img
                        src={`data:${selected.mime};base64,${selected.content}`}
                        alt={selected.name}
                      />
                    ) : (
                      <pre>{text}</pre>
                    )}
                  </>
                ) : (
                  <p>选择左侧文件，在这里查看内容。</p>
                )}
              </article>
            </div>
          </section>
        </div>
      )}
    </>
  );
}
