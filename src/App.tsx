import {
  lazy,
  Suspense,
  useEffect,
  useRef,
  useState,
  useCallback,
  type CSSProperties,
} from "react";
import { useGSAP } from "@gsap/react";
import gsap from "gsap";
import {
  ArrowRight,
  BookOpen,
  Feather,
  Layers,
  Link,
  List,
  Plus,
  Search,
  Sparkles,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { api, connect, type Book, type Session } from "./api";
import Editor from "./Editor";
import ConnectionPanel from "./ConnectionPanel";
import StorageGate, { type StorageStatus } from "./StorageGate";
import ApplicationBar from "./ApplicationBar";
import StartupReveal from "./visual/StartupReveal";
import { getVersion } from "@tauri-apps/api/app";
import { isTauri } from "@tauri-apps/api/core";
import "./storage.css";
import "./workflow-guide.css";
import "./visual/atelier.css";
import "./visual/layout.css";

import SceneHost from "./visual/SceneHost";
import VisualSettings from "./visual/VisualSettings";
import { useVisualPreferences } from "./visual/preferences";
import { useSceneTransition } from "./visual/useSceneTransition";
const PlanningWorkspace = lazy(() => import("./PlanningWorkspace"));
const StudioWorkspace = lazy(() => import("./StudioWorkspace"));
const DISPLAY_BOOKS: Book[] = [
  {
    id: "display-a",
    title: "山海之间",
    premise: "",
    color: "#285851",
    characters: 0,
    saved_at: "",
  },
  {
    id: "display-b",
    title: "长夜来信",
    premise: "",
    color: "#624c44",
    characters: 0,
    saved_at: "",
  },
  {
    id: "display-c",
    title: "未写之书",
    premise: "",
    color: "#3b4b62",
    characters: 0,
    saved_at: "",
  },
];
export default function App() {
  const [introDone, setIntroDone] = useState(false);
  const finishIntro = useCallback(() => setIntroDone(true), []);
  const [books, setBooks] = useState<Book[]>([]);
  const [selected, setSelected] = useState("");
  const [editing, setEditing] = useState<Book>();
  const [connected, setConnected] = useState(false);
  const [vault, setVault] = useState<StorageStatus>();
  const [dataPath, setDataPath] = useState("");
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [create, setCreate] = useState(false);
  const [connection, setConnection] = useState(false);
  const [pair, setPair] = useState(false);
  const [lost, setLost] = useState(false);
  const [sceneEpoch, setSceneEpoch] = useState(0);
  const [visualOpen, setVisualOpen] = useState(false);
  const [planning, setPlanning] = useState(false);
  const [studio, setStudio] = useState(false);
  const [studioIntent, setStudioIntent] = useState<"start" | "write" | "new">("start");
  function openStudio(intent: "start" | "write" | "new") {
    setStudioIntent(intent);
    setGuidedProject(undefined);
    setStudio(true);
  }
  const [guidedProject, setGuidedProject] = useState<string>();
  const [returnToStudio, setReturnToStudio] = useState(false);
  const previousPlanning = useRef(false);
  const { preferences, update, reduced, hidden, storageFailed } =
    useVisualPreferences();
  const flat = preferences.quality === "flat";
  const [busy, setBusy] = useState(false);
  const {
    opening,
    start: startTransition,
    cancel: cancelTransition,
  } = useSceneTransition(reduced || flat || lost || hidden);
  const previousEditing = useRef(false);
  const root = useRef<HTMLDivElement>(null);
  const filtered = books.filter((b) => b.title.includes(search));
  const current = books.find((b) => b.id === selected) ?? filtered[0];
  const showcase = books.length
    ? current
      ? [current, ...filtered.filter((b) => b.id !== current.id)]
      : filtered
    : DISPLAY_BOOKS;
  async function refresh() {
    const list = await api<Book[]>("/books");
    setBooks(list);
    setSelected((old) =>
      list.some((b) => b.id === old) ? old : (list[0]?.id ?? ""),
    );
  }
  async function boot(value?: Session) {
    setBusy(true);
    try {
      const result = await connect(value);
      if (
        isTauri() &&
        (result.app_version !== (await getVersion()) ||
          result.engine_protocol !== 1)
      )
        throw new Error(
          "程序组件版本不一致。请保留完整软件文件夹，使用同一版本的完整包恢复。",
        );
      setDataPath(result.data_directory);
      setVault(result.status === "locked" ? result : undefined);
      if (result.status === "locked") return;
      window.dispatchEvent(new Event("inkrealm-unlocked"));
      await refresh();
      setConnected(true);
      setError("");
      setPair(false);
      if (isTauri())
        await api("/cloud/updates/health", "POST", {
          version: await getVersion(),
        });
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    void boot(); /* only bootstrap once; retries are explicit */
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (!editing && previousEditing.current) {
      document
        .querySelector<HTMLButtonElement>(".round-arrow")
        ?.focus({ preventScroll: true });
    }
    previousEditing.current = Boolean(editing);
  }, [editing]);
  useEffect(() => {
    if (!planning && previousPlanning.current)
      document.querySelector<HTMLButtonElement>(".planning-entry")?.focus();
    previousPlanning.current = planning;
  }, [planning]);
  useEffect(() => {
    if (!create && !pair && !connection && !visualOpen) return;
    const previous = document.activeElement as HTMLElement | null;
    const dialog = document.querySelector<HTMLElement>(".modal-scrim");
    const focusable = () =>
      Array.from(
        dialog?.querySelectorAll<HTMLElement>(
          "button:not(:disabled),input:not(:disabled),textarea,select:not(:disabled),a[href]",
        ) ?? [],
      );
    if (!dialog?.contains(document.activeElement)) focusable()[0]?.focus();
    const trap = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.isComposing && !busy) {
        setCreate(false);
        setPair(false);
        setConnection(false);
        setVisualOpen(false);
      }
      if (event.key !== "Tab") return;
      const list = focusable(),
        first = list[0],
        last = list[list.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    };
    document.addEventListener("keydown", trap);
    return () => {
      document.removeEventListener("keydown", trap);
      previous?.focus();
    };
  }, [create, pair, connection, visualOpen, busy]);
  useGSAP(
    () => {
      if (reduced || editing || planning || hidden) return;
      gsap.from(".reveal", {
        y: 18,
        opacity: 0,
        duration: 0.8,
        stagger: 0.08,
        ease: "power3.out",
        clearProps: "all",
      });
    },
    {
      scope: root,
      dependencies: [editing, planning, reduced, hidden],
      revertOnUpdate: true,
    },
  );

  async function createBook(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const form = new FormData(event.currentTarget);
    try {
      const result = await api<{ id: string }>("/books", "POST", {
        title: form.get("title"),
        premise: form.get("premise"),
      });
      await refresh();
      setSelected(result.id);
      setCreate(false);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  function enter(book: Book) {
    setSelected(book.id);
    startTransition(book.id, () => setEditing(book));
  }
  const flatScene = (
    <div className="flat-books">
      {showcase.slice(0, 3).map((book) => (
        <button
          key={book.id}
          className="flat-book"
          style={{ background: book.color }}
          onClick={() =>
            books.length ? setSelected(book.id) : setCreate(true)
          }
        >
          <span>{book.title}</span>
          <small>INKREALM</small>
        </button>
      ))}
    </div>
  );

  return <>
    {!introDone && <StartupReveal reduced={reduced} onComplete={finishIntro} />}
    <div inert={!introDone}>
    {vault ? <StorageGate status={vault} onOpened={() => void boot()} /> : (
    <div
      ref={root}
      className="app-shell"
      data-reduced={reduced}
      data-reading={preferences.reading}
      style={{ "--reading-size": `${preferences.fontSize}px` } as CSSProperties}
    >
      {connected && <ApplicationBar canRestart={!editing && !planning && !studio && !busy} />}
      {studio ? (
        <Suspense
          fallback={
            <div className="planning-notice" role="status">
              正在打开创作室…
            </div>
          }
        >
          <StudioWorkspace
            initialIntent={studioIntent}
            initialProjectId={guidedProject}
            onPlanning={project => { setStudioIntent("start"); setGuidedProject(project.id); setReturnToStudio(true); setStudio(false); setPlanning(true); }}
            onBack={() => {
              setStudio(false);
              requestAnimationFrame(() =>
                document
                  .querySelector<HTMLButtonElement>(".studio-entry")
                  ?.focus(),
              );
            }}
            reduced={reduced || flat}
            hidden={hidden}
          />
        </Suspense>
      ) : planning ? (
        <Suspense
          fallback={
            <div className="planning-notice" role="status">
              正在打开规划室…
            </div>
          }
        >
          <PlanningWorkspace
            initialProjectId={returnToStudio ? guidedProject : undefined}
            onBack={() => { setPlanning(false); if (returnToStudio) { setStudio(true); setReturnToStudio(false); } }}
            reduced={reduced || flat}
            hidden={hidden}
          />
        </Suspense>
      ) : editing ? (
        <Editor
          key={editing.id}
          book={editing}
          onVisualSettings={() => setVisualOpen(true)}
          onBack={() => {
            setEditing(undefined);
            void refresh().catch((e) => setError(String(e)));
          }}
        />
      ) : (
        <>
          <nav className="top-nav">
            <div className="brand">
              <span className="brand-mark">墨</span>
              <span>
                墨境 <small>INKREALM</small>
              </span>
            </div>
            <div className="nav-current">
              <span className="nav-dot" />
              我的书库
            </div>
            <div className="nav-actions">
              <button
                className="quiet studio-entry"
                disabled={!connected}
                onClick={() => openStudio("start")}
              >
                <BookOpen size={16} />
                打开创作室
              </button>
              <button
                className="quiet planning-entry"
                disabled={!connected}
                onClick={() => setPlanning(true)}
              >
                <Feather size={16} />
                写大纲
              </button>
              <button
                className={`quiet ${reduced ? "active" : ""}`}
                onClick={() => update({ motion: reduced ? "full" : "reduced" })}
              >
                <Sparkles size={16} />
                {reduced ? "已减少动效" : "空间动效"}
              </button>
              <button
                className="quiet"
                disabled={!connected}
                onClick={() => setConnection(true)}
              >
                <Link size={16} />
                AI 设置
              </button>
              <button
                className="quiet"
                onClick={() => setVisualOpen(true)}
                aria-label="视觉与阅读设置"
              >
                <SlidersHorizontal size={16} />
                视觉设置
              </button>
              <span className="avatar">墨</span>
            </div>
          </nav>
          <main className="library">
            <div className="library-intro reveal">
              <div>
                <span className="eyebrow">属于你的故事宇宙</span>
                <h1>
                  万千世界，
                  <br />
                  <em>始于一念。</em>
                </h1>
                <p>把尚未说出口的故事，写成可以走进去的世界。</p>
              </div>
              <button
                className="primary create-top"
                disabled={!connected}
                onClick={() => openStudio("new")}
              >
                <Plus size={17} />
                开始写小说
              </button>
            </div>
            <section className="first-use" aria-label="开始使用墨境">
              <div>
                <h2>今天想写点什么？</h2>
                <p>进入创作室，选一本书就能开始。</p>
              </div>
              <div className="guide-actions">
                <button
                  className="primary"
                  disabled={!connected}
                  onClick={() => openStudio("write")}
                >
                  去写正文
                </button>
                <button
                  className="quiet"
                  disabled={!connected}
                  onClick={() => setPlanning(true)}
                >
                  先想情节
                </button>
              </div>
            </section>
            {error && (
              <div role="alert" className="error-banner">
                {error}{" "}
                {!connected && (
                  <>
                    <button disabled={busy} onClick={() => void boot()}>
                      重新连接
                    </button>
                    <button onClick={() => setPair(true)}>开发配对</button>
                  </>
                )}
              </div>
            )}
            <section className="shelf reveal" aria-label="立体作品书库">
              <div className="shelf-light" aria-hidden="true" />
              <div className="shelf-topline">
                <span>
                  {books.length ? "随手写手稿" : "随手写手稿 · 封面示意"}
                </span>
                <button
                  className="quiet"
                  onClick={() => {
                    if (lost) {
                      setLost(false);
                      update({ quality: "balanced" });
                      setSceneEpoch((v) => v + 1);
                    } else update({ quality: flat ? "balanced" : "flat" });
                  }}
                >
                  {flat || lost ? <Layers size={15} /> : <List size={15} />}
                  {flat || lost ? "立体陈列" : "平面陈列"}
                </button>
              </div>
              <SceneHost
                books={showcase}
                selected={current?.id ?? "display-b"}
                reduced={reduced}
                hidden={hidden}
                quality={preferences.quality}
                failed={lost}
                epoch={sceneEpoch}
                opening={opening}
                fallback={flatScene}
                onSelect={(id) => {
                  if (books.length) setSelected(id);
                  else setCreate(true);
                }}
                onFailure={() => setLost(true)}
              />
              {lost && (
                <p className="scene-notice" role="status">
                  立体场景暂不可用，作品仍可打开。
                </p>
              )}
              {opening && (
                <p className="scene-notice">
                  <button onClick={cancelTransition}>取消转场（Esc）</button>
                </p>
              )}
              <div className="shelf-bottom">
                <div>
                  <span className="eyebrow">
                    {current ? "继续你的故事" : "留一处空白，给你的第一部作品"}
                  </span>
                  <h2>{current?.title ?? "下一本书，等你命名。"}</h2>
                  <p>
                    {current?.premise ||
                      "创作从不需要准备好所有答案。先写下一个让你心动的念头。"}
                  </p>
                </div>
                <button
                  className="round-arrow"
                  disabled={!connected}
                  aria-label={current ? "进入写作室" : "创建第一部作品"}
                  onClick={() => (current ? enter(current) : setCreate(true))}
                >
                  <ArrowRight size={26} />
                </button>
              </div>
            </section>
            <section className="manuscripts reveal">
              <div className="section-heading">
                <h2>
                  随手写手稿{" "}
                  <span>{books.length.toString().padStart(2, "0")}</span>
                </h2>
                <label className="search">
                  <Search size={16} />
                  <input
                    aria-label="搜索作品"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="寻找一个故事"
                  />
                </label>
              </div>
              {!books.length ? (
                <div className="empty-library">
                  <Feather size={25} />
                  <div>
                    <strong>故事的位置已经留好。</strong>
                    <p>
                      新建一部作品，保存你的第一章。陈列中的书封只是视觉示意。
                    </p>
                  </div>
                  <button
                    className="quiet"
                    disabled={!connected}
                    onClick={() => setCreate(true)}
                  >
                    开始写作 <ArrowRight size={16} />
                  </button>
                </div>
              ) : filtered.length ? (
                <div className="manuscript-list">
                  {filtered.map((book) => (
                    <button
                      key={book.id}
                      className={`manuscript-row ${selected === book.id ? "selected" : ""}`}
                      onClick={() => setSelected(book.id)}
                      onDoubleClick={() => enter(book)}
                    >
                      <span
                        className="mini-cover"
                        style={{ background: book.color }}
                      >
                        <BookOpen size={19} />
                      </span>
                      <span className="row-title">
                        <strong>{book.title}</strong>
                        <small>{book.premise || "尚未填写故事起点"}</small>
                      </span>
                      <span>{book.characters.toLocaleString()} 字符</span>
                      <span className="row-date">
                        {new Date(book.saved_at).toLocaleDateString("zh-CN")}
                      </span>
                      <ArrowRight size={17} />
                    </button>
                  ))}
                </div>
              ) : (
                <p className="muted">没有找到匹配的作品。</p>
              )}
            </section>
            <footer className="library-footer">
              <span>
                <i className={connected ? "good" : ""} />
                {connected ? "已就绪，可以写作" : "正在连接本机写作服务"}
              </span>
              <span title={dataPath}>
                随手写与创作室分开保存；长篇小说请进入创作室
              </span>
              <span>让想象，有处可栖。</span>
            </footer>
          </main>
        </>
      )}
      {visualOpen && (
        <VisualSettings
          value={preferences}
          update={update}
          storageFailed={storageFailed}
          onClose={() => setVisualOpen(false)}
        />
      )}
      {create && (
        <div className="modal-scrim">
          <form
            className="dialog"
            onSubmit={(event) => void createBook(event)}
            role="dialog"
            aria-modal="true"
            aria-labelledby="create-title"
          >
            <button
              type="button"
              className="dialog-close icon-button"
              aria-label="关闭新建"
              onClick={() => setCreate(false)}
            >
              <X size={20} />
            </button>
            <span className="eyebrow">一部新作</span>
            <h2 id="create-title">
              给这个世界，
              <br />
              一个名字。
            </h2>
            <label className="field-label" htmlFor="book-title">
              作品名称
            </label>
            <input
              id="book-title"
              name="title"
              maxLength={80}
              required
              autoFocus
              placeholder="你的书名"
            />
            <label className="field-label" htmlFor="book-premise">
              故事的起点 <span>选填</span>
            </label>
            <textarea
              id="book-premise"
              name="premise"
              maxLength={2000}
              rows={4}
              placeholder="一个人，一个愿望，一件再也无法挽回的事……"
            />
            <p className="note">保存到本机原型资料库。不会自动调用模型。</p>
            {error && (
              <p role="alert" className="error-text">
                {error}
              </p>
            )}
            <button className="primary full" disabled={busy || !connected}>
              {busy ? "正在创建" : "创建作品"}
              <ArrowRight size={18} />
            </button>
          </form>
        </div>
      )}
      {connection && <ConnectionPanel onClose={() => setConnection(false)} />}
      {pair && (
        <div className="modal-scrim">
          <form
            className="dialog"
            onSubmit={(e) => {
              e.preventDefault();
              const data = new FormData(e.currentTarget);
              void boot({
                url: String(data.get("url")),
                token: String(data.get("token")),
              });
            }}
          >
            <button
              type="button"
              className="dialog-close icon-button"
              aria-label="关闭配对"
              onClick={() => setPair(false)}
            >
              <X size={20} />
            </button>
            <h2>开发浏览器配对</h2>
            <p className="muted">
              仅供本机开发。使用引擎启动握手中的地址和临时会话；不保存在浏览器。
            </p>
            <label className="field-label">
              回环地址
              <input name="url" required placeholder="http://127.0.0.1:端口" />
            </label>
            <label className="field-label">
              临时会话
              <input name="token" type="password" required autoComplete="off" />
            </label>
            <button className="primary full" disabled={busy}>
              连接
            </button>
          </form>
        </div>
      )}
    </div>
    )}</div>
  </>;
}
