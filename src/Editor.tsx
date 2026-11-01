import { useCallback, useEffect, useRef, useState } from "react";
import { isTauri } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import {
  ArrowLeft,
  Download,
  Expand,
  PanelRightClose,
  Play,
  Save,
  Square,
  SlidersHorizontal,
} from "lucide-react";
import { api, exportText, stream, type Book, type Draft } from "./api";

export default function Editor({
  book,
  onBack,
  onVisualSettings,
}: {
  book: Book;
  onBack: () => void;
  onVisualSettings: () => void;
}) {
  const [text, setText] = useState("");
  const [ready, setReady] = useState(false);
  const [status, setStatus] = useState("正在读取本地草稿");
  const [error, setError] = useState("");
  const [candidate, setCandidate] = useState("");
  const [candidateStatus, setCandidateStatus] = useState("尚未运行");
  const [running, setRunning] = useState(false);
  const [focus, setFocus] = useState(false);
  const local = useRef({
    text: "",
    saved: "",
    revision: 0,
    composing: false,
    ready: false,
  });
  const saving = useRef<Promise<void> | null>(null);
  const abort = useRef<AbortController | null>(null);
  const editor = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    let alive = true;
    api<Draft>(`/books/${book.id}/draft`)
      .then((draft) => {
        if (!alive) return;
        local.current = {
          text: draft.content,
          saved: draft.content,
          revision: draft.revision,
          composing: false,
          ready: true,
        };
        setText(draft.content);
        setReady(true);
        setStatus("已保存到本机");
      })
      .catch((e) => {
        if (alive) setError(String(e));
      });
    return () => {
      alive = false;
      abort.current?.abort();
    };
  }, [book.id]);

  useEffect(() => {
    if (ready && document.activeElement === document.body)
      editor.current?.focus({ preventScroll: true });
  }, [ready]);

  const save = useCallback(async (): Promise<void> => {
    if (!local.current.ready) throw new Error("草稿尚未加载，请保留窗口。");
    if (local.current.composing)
      throw new Error("请先完成当前输入法选词，再保存或离开。");
    if (saving.current) await saving.current;
    const snapshot = local.current.text;
    if (snapshot === local.current.saved) return;
    setStatus("保存中");
    const operation = (async () => {
      const saved = await api<Draft>(`/books/${book.id}/draft`, "PUT", {
        content: snapshot,
        base_revision: local.current.revision,
      });
      local.current.saved = saved.content;
      local.current.revision = saved.revision;
      setStatus(
        local.current.text === saved.content && !local.current.composing
          ? "已保存到本机"
          : "有未保存修改",
      );
      setError("");
    })();
    saving.current = operation;
    try {
      await operation;
    } catch (e) {
      setStatus("保存失败");
      setError(String(e));
      throw e;
    } finally {
      if (saving.current === operation) saving.current = null;
    }
  }, [book.id]);

  const flush = useCallback(async () => {
    if (!local.current.ready) return;
    await save();
    if (local.current.text !== local.current.saved) await save();
    if (local.current.text !== local.current.saved || local.current.composing)
      throw new Error("仍有未保存输入，请重试。");
  }, [save]);

  useEffect(() => {
    if (!ready) return;
    const timer = setTimeout(() => {
      if (!local.current.composing) void save().catch(() => {});
    }, 750);
    return () => clearTimeout(timer);
  }, [text, ready, save]);

  useEffect(() => {
    const timer = setInterval(() => {
      if (local.current.ready && !local.current.composing)
        void save().catch(() => {});
    }, 3000);
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (
        local.current.text !== local.current.saved ||
        local.current.composing
      ) {
        event.preventDefault();
        event.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", beforeUnload);
    let disposed = false;
    let unlisten: (() => void) | undefined;
    if (isTauri()) {
      void getCurrentWindow()
        .onCloseRequested(async (event) => {
          event.preventDefault();
          try {
            await flush();
            abort.current?.abort();
            unlisten?.();
            await getCurrentWindow().close();
          } catch (e) {
            setError(String(e));
          }
        })
        .then((off) => {
          if (disposed) off();
          else unlisten = off;
        });
    }
    return () => {
      disposed = true;
      clearInterval(timer);
      window.removeEventListener("beforeunload", beforeUnload);
      unlisten?.();
    };
  }, [flush, save]);

  async function back() {
    try {
      await flush();
      abort.current?.abort();
      onBack();
    } catch (e) {
      setError(String(e));
    }
  }

  async function demo() {
    const controller = new AbortController();
    abort.current = controller;
    setCandidate("");
    setRunning(true);
    setCandidateStatus("本地演示正在输出");
    try {
      await stream("/demo/stream", controller.signal, (event) => {
        if (event.type === "delta")
          setCandidate((current) => current + (event.text ?? ""));
        if (event.type === "completed")
          setCandidateStatus("演示完成 · 未调用模型");
      });
    } catch (e) {
      setCandidateStatus(
        controller.signal.aborted ? "已取消 · 候选未完成" : String(e),
      );
    } finally {
      setRunning(false);
    }
  }

  return (
    <section className={`workspace ${focus ? "focused" : ""}`}>
      <header className="work-header">
        <button
          className="icon-button"
          onClick={() => void back()}
          aria-label="返回书库"
        >
          <ArrowLeft size={20} />
        </button>
        <div>
          <span className="eyebrow">写作室</span>
          <h2>{book.title}</h2>
        </div>
        <span className="save-state" role="status">
          <i className={status === "已保存到本机" ? "good" : ""} />
          {status}
        </span>
        <button
          className="quiet"
          onClick={() => void save().catch(() => {})}
          disabled={!ready}
        >
          <Save size={16} />
          保存
        </button>
        <button
          className="quiet"
          onClick={() => exportText(book.title + "-草稿", local.current.text)}
        >
          <Download size={16} />
          保存到资料柜
        </button>
        <button
          className="icon-button"
          aria-label="视觉与阅读设置"
          onClick={onVisualSettings}
        >
          <SlidersHorizontal size={18} />
        </button>
        <button
          className="icon-button"
          aria-label={focus ? "退出专注" : "专注模式"}
          onClick={() => setFocus((v) => !v)}
        >
          <Expand size={18} />
        </button>
      </header>
      {error && (
        <div className="error-banner" role="alert">
          {error}{" "}
          <button
            onClick={() =>
              exportText(book.title + "-恢复副本", local.current.text)
            }
          >
            将当前输入保存到资料柜
          </button>
        </div>
      )}
      <div className="work-grid">
        {!focus && (
          <aside className="chapter-nav">
            <span className="eyebrow">手稿</span>
            <button className="chapter-current">
              第一章 <span>草稿</span>
            </button>
            <p>
              这里适合随手记下一段灵感。要写多章小说、设计剧情或使用
              AI，请返回书库，打开创作室。
            </p>
            <div className="small-rule" />
            <span className="eyebrow">故事的起点</span>
            <p>
              {book.premise || "还没有写下故事的起点。先从你想留下的一幕开始。"}
            </p>
          </aside>
        )}
        <article className="paper">
          <div className="paper-top">
            <span>第一章</span>
            <span>手写草稿</span>
          </div>
          <h1>故事，从这里开始。</h1>
          <textarea
            ref={editor}
            aria-label="小说正文"
            value={text}
            disabled={!ready}
            spellCheck={false}
            placeholder="落下第一句话。人物尚未开口，世界已经在等。"
            onChange={(e) => {
              local.current.text = e.target.value;
              setText(e.target.value);
              setStatus("有未保存修改");
            }}
            onCompositionStart={() => {
              local.current.composing = true;
              setStatus("输入中 · 尚未保存");
            }}
            onCompositionEnd={(e) => {
              local.current.composing = false;
              local.current.text = e.currentTarget.value;
              setText(e.currentTarget.value);
              void save().catch(() => {});
            }}
          />
          <footer>
            <span>{Array.from(text).length.toLocaleString()} 字符</span>
            <span>随手写 · 与创作室作品分开保存</span>
          </footer>
        </article>
        {!focus && (
          <aside className="candidate-panel">
            <div className="panel-heading">
              <span>候选区</span>
              <PanelRightClose size={17} />
            </div>
            <h3>
              让文字流动，
              <br />
              让决定留给你。
            </h3>
            <p className="muted">
              播放一段示例，看看文字逐句出现的效果。不会改动左侧手稿，也不会使用
              AI 额度。
            </p>
            <button
              className="outline full"
              disabled={!ready}
              onClick={() => (running ? abort.current?.abort() : void demo())}
            >
              {running ? <Square size={15} /> : <Play size={15} />}
              {running ? "停止示例" : "播放写作示例"}
            </button>
            <span className="candidate-state" role="status">
              {candidateStatus}
            </span>
            <div className="candidate-text">
              {candidate || "候选文字将出现在这里。\n你的正文始终留在纸面上。"}
            </div>
            <div className="note">
              这里播放的是固定示例。需要 AI 帮你写新内容时，请使用创作室里的“AI
              帮我写”。
            </div>
          </aside>
        )}
      </div>
    </section>
  );
}
