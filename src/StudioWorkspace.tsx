import { Suspense, lazy, useEffect, useRef, useState } from "react";
import { isTauri } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import {
  ArrowLeft,
  BookOpen,
  Feather,
  Save,
  Download,
  Layers,
  RefreshCw,
} from "lucide-react";
import { api, exportText } from "./api";
import type { Project, WorkspaceStatus } from "./planning";
import {
  command,
  hash,
  studioBase,
  uid,
  type Chapter,
  type ChapterState,
  type DraftSession,
  type StudioState,
  type Version,
} from "./studio";
const StudioRunPanel = lazy(() => import("./StudioRunPanel"));
const StudioMemoryPanel = lazy(() => import("./StudioMemoryPanel"));
const StudioPreferencePanel = lazy(() => import("./StudioPreferencePanel"));
const StudioRefinementPanel = lazy(() => import("./StudioRefinementPanel"));
const StudioDetectionPanel = lazy(() => import("./StudioDetectionPanel"));
const StudioEvaluationPanel = lazy(() => import("./StudioEvaluationPanel"));
const StudioLongformPanel = lazy(() => import("./StudioLongformPanel"));
const StudioResearchPanel = lazy(() => import("./StudioResearchPanel"));
const StudioLongformEvaluation = lazy(() => import("./StudioLongformEvaluation"));
import WorkspaceBackupPanel from "./WorkspaceBackupPanel";
import StudioCatalog from "./StudioCatalog";
const StudioWritingRules = lazy(() => import("./StudioWritingRules"));
const StudioBookCopy = lazy(() => import("./StudioBookCopy"));
const StudioStoryWorkshop = lazy(() => import("./StudioStoryWorkshop"));
const StudioWorld = lazy(() => import("./StudioWorld"));
const StudioAtlas = lazy(() => import("./StudioAtlas"));
const StudioWorldExchange = lazy(() => import("./StudioWorldExchange"));
import type { WorkshopSeed } from "./workshop";
import { useCompositionGuard } from "./ime";
import WorkflowGuide, {
  workspaceTools,
  type StudioTab as Tab,
} from "./WorkflowGuide";
import "./studio.css";
import "./author-tools.css";
import CreatorStart, { authorJourneys } from "./CreatorStart";
const StudioListen = lazy(() => import("./StudioListen"));
const StudioSubmission = lazy(() => import("./StudioSubmission"));
const StudioMarket = lazy(() => import("./StudioMarket"));
const StudioDesign = lazy(() => import("./StudioDesign"));
const StudioPlanMap = lazy(() => import("./StudioPlanMap"));
const StudioRelations = lazy(() => import("./StudioRelations"));

function versionOrigin(createdBy: string) {
  const labels: Record<string, string> = {
    author: "作者编写",
    model: "AI 生成",
    "draft-recovery:author": "从作者草稿恢复",
    "draft-recovery:model": "从 AI 草稿恢复",
  };
  return Object.hasOwn(labels, createdBy) ? labels[createdBy] : "其他来源";
}

export default function StudioWorkspace({
  onBack,
  reduced,
  hidden,
  initialProjectId,
  onPlanning,
}: {
  onBack: () => void;
  reduced: boolean;
  hidden: boolean;
  initialProjectId?: string;
  onPlanning: (project: Project) => void;
}) {
  const [status, setStatus] = useState<WorkspaceStatus>();
  const [projects, setProjects] = useState<Project[]>([]);
  const [project, setProject] = useState<Project>();
  const [state, setState] = useState<StudioState>();
  const [chapter, setChapter] = useState<Chapter>();
  const [details, setDetails] = useState<ChapterState>();
  const [version, setVersion] = useState<Version>();
  const [draft, setDraft] = useState<DraftSession>();
  const [text, setText] = useState("");
  const [baseline, setBaseline] = useState("");
  const [comparison, setComparison] = useState("");
  const [tab, setTab] = useState<Tab>("start");
  const [journey, setJourney] = useState<number>();
  const [researchGoal, setResearchGoal] = useState("");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [childBusy, setChildBusy] = useState(false);
  const [workshopSeed, setWorkshopSeed] = useState<WorkshopSeed>();
  const [explorerFocus, setExplorerFocus] = useState<{
    project_id: string;
    id: string;
    name: string;
    entity_type: string;
  }>();
  const ime = useCompositionGuard();
  const { composing } = ime;
  const [error, setError] = useState("");
  const [closeNotice, setCloseNotice] = useState("");
  const [notice, setNotice] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [note, setNote] = useState("");
  const [withdrawReason, setWithdrawReason] = useState("");
  const [withdrawConfirmed, setWithdrawConfirmed] = useState(false);
  const [resolutions, setResolutions] = useState<Record<string, string>>({});
  const pending = useRef<{ content: string; seq: number; hash: string } | null>(
    null,
  );
  const requestIds = useRef(new Map<string, string>());
  const saving = useRef(false);
  const closeGuard = useRef(false);
  const dirty = Boolean(draft && text !== baseline);
  const locked = busy || childBusy || dirty || composing;
  const base = project ? studioBase(project) : "";
  const chapterPath = chapter ? `${base}/chapters/${chapter.id}` : "";
  const lastAcceptance = details?.acceptance.events.at(-1);
  function requestId(key: string) {
    let value = requestIds.current.get(key);
    if (!value) {
      value = uid();
      requestIds.current.set(key, value);
    }
    return value;
  }

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const value = await api<WorkspaceStatus>("/workspace/status");
        const books =
          value.state === "ready"
            ? await api<Project[]>("/workspace/projects")
            : [];
        if (!cancelled) {
          setStatus(value);
          setProjects(books);
          const selected = books.find(book => book.id === initialProjectId);
          if (selected) {
            const current = await api<StudioState>(`${studioBase(selected)}/state`);
            if (!cancelled) { setProject(selected); setState(current); }
          }
        }
      } catch (e) {
        if (!cancelled) setError(String(e));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [initialProjectId]);
  useEffect(() => {
    closeGuard.current = locked;
    const guard = (e: BeforeUnloadEvent) => {
      if (closeGuard.current) {
        e.preventDefault();
        e.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [locked]);
  useEffect(() => {
    let disposed = false;
    let unlisten: (() => void) | undefined;
    if (isTauri())
      void getCurrentWindow()
        .onCloseRequested((event) => {
          if (closeGuard.current) {
            event.preventDefault();
            setCloseNotice(
              "已拦截关闭。请完成输入并保存、结束运行后再关闭窗口。",
            );
          }
        })
        .then((fn) => {
          if (disposed) fn();
          else unlisten = fn;
        });
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, []);

  async function action(task: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    setCloseNotice("");
    try {
      await task();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function refresh() {
    if (!project) return;
    setState(await api<StudioState>(`${base}/state`));
    if (chapter) setDetails(await api<ChapterState>(chapterPath));
  }
  async function chooseProject(book: Project) {
    const next = await api<StudioState>(`${studioBase(book)}/state`);
    setProject(book);
    setTab("start");
    setJourney(undefined);
    setResearchGoal("");
    setState(next);
    setChapter(undefined);
    setDetails(undefined);
    setDraft(undefined);
    setVersion(undefined);
    setText("");
    setBaseline("");
    setComparison("");
    setTitle("");
    setConfirmed(false);
  }
  async function chooseChapter(value: Chapter) {
    const next = await api<ChapterState>(`${base}/chapters/${value.id}`);
    const accepted = next.versions.find(
      (v) => v.id === next.acceptance.current_version,
    );
    const content = accepted
      ? (
          await api<{ content: string }>(
            `${base}/chapters/${value.id}/versions/${accepted.id}`,
          )
        ).content
      : "";
    setChapter(value);
    setDetails(next);
    setVersion(accepted);
    setText(content);
    setBaseline(content);
    setComparison(content);
    setDraft(undefined);
    pending.current = null;
    setConfirmed(false);
    setNote("");
    setWithdrawConfirmed(false);
    setWithdrawReason("");
    setResolutions({});
    setTab(current => current === "start" ? "write" : current);
  }
  async function createDraft() {
    if (!details) return;
    const current = details.acceptance.current_version;
    const content = current
      ? (await api<{ content: string }>(`${chapterPath}/versions/${current}`))
          .content
      : "";
    const next = await command<DraftSession>(`${chapterPath}/drafts`, {
      draft_id: requestId(
        "draft:" + chapterPath + ":" + details.acceptance.base_revision,
      ),
      writer_session_id: requestId("writer:" + chapterPath),
      base_accepted_revision: details.acceptance.base_revision,
      expected_current_version: current,
    });
    const restored =
      next.ack_seq > 0
        ? (
            await api<{ content: string }>(
              `${chapterPath}/drafts/${next.id}?edit_seq=${next.ack_seq}`,
            )
          ).content
        : content;
    setDraft(next);
    setVersion(undefined);
    setText(restored);
    setBaseline(restored);
    pending.current = null;
    setNotice("作者草稿已建立。输入稳定后自动保存；正式稿需另行接受。");
  }
  async function save() {
    if (!draft || composing || saving.current) return;
    saving.current = true;
    setBusy(true);
    setError("");
    setCloseNotice("");
    try {
      const packet = pending.current ?? {
        content: text,
        seq: draft.ack_seq + 1,
        hash: await hash(text),
      };
      pending.current = packet;
      const result = await api<{ state: DraftSession }>(
        `${chapterPath}/drafts/${draft.id}`,
        "PUT",
        {
          content: packet.content,
          content_hash: packet.hash,
          edit_seq: packet.seq,
          writer_session_id: draft.writer_session_id,
          base_accepted_revision: draft.base_accepted_revision,
          composition_pending: false,
        },
      );
      // A successful PUT has committed and verified the blob. Its state omits
      // the listing-only recoverable flag; retain that fact in the local list.
      const savedDraft = { ...result.state, recoverable: true };
      setDraft(savedDraft);
      setDetails((current) =>
        current
          ? {
              ...current,
              drafts: current.drafts.some((item) => item.id === result.state.id)
                ? current.drafts.map((item) =>
                    item.id === savedDraft.id ? savedDraft : item,
                  )
                : [...current.drafts, savedDraft],
            }
          : current,
      );
      setBaseline(packet.content);
      pending.current = null;
      setNotice(`已持久保存 · 编辑序号 ${result.state.ack_seq}`);
    } catch (e) {
      setError(String(e) + "；当前输入保留，请重试保存或导出。");
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }
  useEffect(() => {
    if (!dirty || composing || busy || error || hidden) return;
    const timer = setTimeout(() => {
      void save();
    }, 1000);
    return () => clearTimeout(timer);
    // Save the exact render snapshot; retries retain the same packet until its ACK.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text, dirty, composing, busy, error, hidden]);

  async function viewVersion(value: Version) {
    const result = await api<{ content: string }>(
      `${chapterPath}/versions/${value.id}`,
    );
    setVersion(value);
    setDraft(undefined);
    setText(result.content);
    setBaseline(result.content);
    setConfirmed(false);
    setNote("");
    setResolutions({});
  }
  const provenance = details?.provenance.find(
    (p) => p.version_id === version?.id,
  );
  const unresolved = provenance?.payload.unresolved ?? [];

  return (
    <section className="studio" data-still={reduced || hidden}>
      <header className="studio-header">
        <button className="quiet" disabled={locked} onClick={onBack}>
          <ArrowLeft size={17} />
          返回书库
        </button>
        <div className="studio-wordmark">
          <Feather size={23} />
          <span>
            墨境 · 创作室<small>THE MANUSCRIPT ATELIER</small>
          </span>
        </div>
        <span role="status" className="studio-status">
          {busy
            ? "正在处理…"
            : composing
              ? "输入法组合中"
              : dirty
                ? "尚未保存"
                : notice || "本地作品 · 作者决定"}
        </span>
      </header>
      {error && (
        <p className="studio-alert" role="alert">
          {error}
        </p>
      )}
      {closeNotice && (
        <p className="studio-alert" role="status">
          {closeNotice}
        </p>
      )}
      <div className="studio-layout" data-author-tool={["start", "listen", "submission", "market", "design", "plan-map", "relations"].includes(tab)}>
        <aside className="studio-shelf">
          <div className="studio-emblem" aria-hidden="true">
            <i />
            <i />
            <i />
            <span>墨</span>
          </div>
          <h2>我的作品</h2>
          {status?.state === "needs_attention" && (
            <>
              <p>{status?.message || "先建立正式作品资料库，再开始创作。"}</p>
              <button
                disabled={busy}
                onClick={() =>
                  void action(async () => {
                    setStatus(
                      await api<WorkspaceStatus>(
                        "/workspace/initialize",
                        "POST",
                        { migrate: status?.state === "needs_attention" },
                      ),
                    );
                    setProjects(await api<Project[]>("/workspace/projects"));
                  })
                }
              >
                {status?.state === "needs_attention"
                  ? "备份并升级资料库"
                  : "建立作品资料库"}
              </button>
            </>
          )}
          <StudioCatalog
            items={projects}
            selectedId={project?.id}
            label="作品目录"
            disabled={locked}
            onSelect={(book) => void action(() => chooseProject(book))}
            renderLabel={(book) => (
              <>
                <BookOpen size={16} />
                {book.title}
              </>
            )}
          />
          {(status?.state === "ready" ||
            status?.state === "not_initialized") && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void action(async () => {
                  if (status?.state === "not_initialized") {
                    const initialized = await api<WorkspaceStatus>(
                      "/workspace/initialize",
                      "POST",
                      { migrate: false },
                    );
                    setStatus(initialized);
                    if (initialized.state !== "ready")
                      throw new Error(
                        "作品资料还没有准备好，请查看页面提示后重试。",
                      );
                  }
                  const book = await api<Project>(
                    "/workspace/projects",
                    "POST",
                    { title, request_id: requestId("project:" + title) },
                  );
                  setProjects(await api<Project[]>("/workspace/projects"));
                  await chooseProject(book);
                });
              }}
            >
              <label>
                新作品书名
                <input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  maxLength={200}
                  disabled={locked}
                />
              </label>
              <button disabled={locked || !title.trim()}>建立作品</button>
            </form>
          )}
          {state && (
            <>
              <div className="studio-rule" />
              <h3>章节目录</h3>
              <StudioCatalog
                key={state.project.id}
                items={state.chapters}
                selectedId={chapter?.id}
                label="章节目录"
                disabled={locked}
                onSelect={(item) => void action(() => chooseChapter(item))}
                renderLabel={(item) => (
                  <>
                    <small>{String(item.position).padStart(2, "0")}</small>
                    {item.title}
                  </>
                )}
              />
              <button
                disabled={locked}
                onClick={() =>
                  void action(async () => {
                    const next = await api<Chapter>(
                      `${base}/chapters`,
                      "POST",
                      {
                        request_id: requestId(
                          "chapter:" + base + ":" + state.chapters.length,
                        ),
                        title: `第 ${state.chapters.length + 1} 章`,
                      },
                    );
                    await refresh();
                    await chooseChapter(next);
                  })
                }
              >
                ＋ 新建章节
              </button>
            </>
          )}
        </aside>
        <main className="studio-main">
          <Suspense fallback={<p role="status">正在打开工具…</p>}>
          {tab === "start" && state && <CreatorStart disabled={locked} onChoose={index => { setJourney(index); setTab(authorJourneys[index].steps[0].tab); }} />}
          {project && journey !== undefined && <nav className="creator-journey" aria-label="当前创作步骤"><strong>{authorJourneys[journey].title}</strong>{authorJourneys[journey].steps.map((step, i) => <button key={step.tab} disabled={locked} aria-current={tab === step.tab ? "step" : undefined} onClick={() => setTab(step.tab)}>{i + 1}. {step.label}</button>)}<button disabled={locked} onClick={() => { setJourney(undefined); setTab("start"); }}>换个目标</button></nav>}
          <details className="studio-all-tools" open={tab !== "start"}><summary>全部创作工具</summary>
          <nav className="studio-tool-groups" aria-label="创作工具">
            {workspaceTools.map((group) => (
              <details
                key={group.label}
                open={group.tools.some(([key]) => key === tab)}
              >
                <summary>{group.label}</summary>
                <div className="studio-tabs">
                  {group.tools.map(([key, label]) => (
                    <button
                      key={key}
                      aria-current={tab === key ? "page" : undefined}
                      disabled={locked || (!project && key !== "backup")}
                      onClick={() => setTab(key)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </details>
            ))}
          </nav>
          </details>
          {tab !== "start" && (project || tab === "backup") && (
            <WorkflowGuide key={tab} page={tab} />
          )}
          {locked && (
            <p className="workflow-guide-tip" role="status">
              暂时不能切换页面：请先完成中文输入、保存当前修改，或等待正在进行的操作结束。
            </p>
          )}
          {tab === "backup" ? (
            <WorkspaceBackupPanel onBusy={setChildBusy} />
          ) : !project ? (
            <div className="studio-empty">
              <small>每一个故事，都从一次选择开始</small>
              <h1>
                把心里的世界
                <br />
                写成可抵达的地方。
              </h1>
              <p>在左侧选一本书，或输入书名，点“建立作品”。</p>
            </div>
          ) : (
            <>
              <div className="studio-title">
                <div>
                  <small>{project.title}</small>
                  <h1>{chapter?.title ?? "开始这部作品"}</h1>
                </div>
                <span className="studio-watermark">
                  {state?.readiness.memory_ready
                    ? "故事记忆可用"
                    : state?.readiness.epoch
                      ? "故事记忆需更新"
                      : "新作品"}
                </span>
              </div>
              {tab === "write" && (
                <>
                  <div className="studio-toolbar">
                    <button
                      disabled={!chapter || locked}
                      onClick={() => void action(createDraft)}
                    >
                      <Feather size={15} />
                      开始写／修改这一章
                    </button>
                    <button
                      disabled={!draft || busy || composing}
                      onClick={() => void save()}
                    >
                      <Save size={15} />
                      保存草稿
                    </button>
                    <button
                      disabled={!chapter || composing}
                      onClick={() =>
                        exportText(
                          (chapter?.title ?? "正文") +
                            (draft ? "-作者草稿" : "-所选版本"),
                          text,
                        )
                      }
                    >
                      <Download size={15} />
                      导出所选文本
                    </button>
                    <button
                      disabled={locked || !chapter}
                      onClick={() => void action(refresh)}
                      aria-label="刷新章节"
                    >
                      <RefreshCw size={15} />
                    </button>
                  </div>
                  {chapter ? (
                    <div className="studio-paper">
                      <div className="studio-paper-meta">
                        <span>
                          {draft
                            ? "作者工作稿"
                            : version
                              ? "已保存版本 · 只读"
                              : "还没有正文"}
                        </span>
                        <span>{Array.from(text).length} 字符</span>
                      </div>
                      <textarea
                        aria-label="章节正文"
                        value={text}
                        readOnly={!draft}
                        onChange={(e) => setText(e.target.value)}
                        {...ime.handlers}
                        spellCheck={false}
                        placeholder="点“开始写／修改这一章”就能输入，也可以去“AI 帮我写”准备初稿。"
                      />
                      {draft?.base_conflict && (
                        <p role="alert">
                          正式基准已变化。草稿仍保留，请导出并回读新的正式稿；不能直接覆盖。
                        </p>
                      )}
                    </div>
                  ) : (
                    <p className="studio-hint">从左侧新建或选择章节。</p>
                  )}
                  {draft && (
                    <div className="studio-review">
                      <button
                        disabled={busy || dirty || composing || !draft.ack_seq}
                        onClick={() =>
                          void action(async () => {
                            const result = await command<{
                              version_id: string;
                            }>(`${chapterPath}/drafts/${draft.id}/recover`, {
                              edit_seq: draft.ack_seq,
                              content_hash: draft.content_hash,
                              author_confirmed: true,
                            });
                            const next = await api<ChapterState>(chapterPath);
                            setDetails(next);
                            await viewVersion(
                              next.versions.find(
                                (v) => v.id === result.version_id,
                              )!,
                            );
                            setNotice("已恢复为候选，尚未接受为正式稿。");
                          })
                        }
                      >
                        将已保存草稿恢复为候选
                      </button>
                    </div>
                  )}
                  {version && (
                    <div className="studio-review">
                      <h2>作者回读</h2>
                      <details>
                        <summary>与当前正式稿对照</summary>
                        <pre>{comparison || "当前没有正式稿。"}</pre>
                      </details>
                      <label>
                        <input
                          type="checkbox"
                          checked={confirmed}
                          onChange={(e) => setConfirmed(e.target.checked)}
                        />
                        我已回读连续性、人物声音和修改接缝，确认接受所选版本
                      </label>
                      <label>
                        回读记录
                        <textarea
                          value={note}
                          onChange={(e) => setNote(e.target.value)}
                          maxLength={4000}
                        />
                      </label>
                      {unresolved.map((item) => (
                        <label key={item}>
                          {item}
                          <input
                            value={resolutions[item] ?? ""}
                            onChange={(e) =>
                              setResolutions({
                                ...resolutions,
                                [item]: e.target.value,
                              })
                            }
                          />
                        </label>
                      ))}
                      <button
                        disabled={
                          busy ||
                          !confirmed ||
                          !note.trim() ||
                          unresolved.some(
                            (item) => !resolutions[item]?.trim(),
                          ) ||
                          version.id === details?.acceptance.current_version
                        }
                        onClick={() =>
                          void action(async () => {
                            if (!details) return;
                            const review = {
                              decision: "approved",
                              reviewer: "author",
                              reviewed_hash: version.content_hash,
                              ...(provenance
                                ? {
                                    continuity_checked: true,
                                    voice_checked: true,
                                    seams_checked: true,
                                    note,
                                    resolutions: unresolved.map((item) => ({
                                      item,
                                      note: resolutions[item],
                                    })),
                                  }
                                : { note }),
                            };
                            await command(
                              `${chapterPath}/versions/${version.id}/accept`,
                              {
                                base_revision: details.acceptance.base_revision,
                                expected_current_version:
                                  details.acceptance.current_version,
                                candidate_hash: version.content_hash,
                                review,
                                request_id: requestId(
                                  "accept:" +
                                    version.id +
                                    ":" +
                                    JSON.stringify(review),
                                ),
                                author_confirmed: true,
                              },
                            );
                            await refresh();
                            setComparison(text);
                            setConfirmed(false);
                            setNotice("已接受为正式稿，故事记忆进入更新待办。");
                          })
                        }
                      >
                        接受为正式稿
                      </button>
                    </div>
                  )}
                </>
              )}
              {tab === "run" && state && (
                <StudioRunPanel
                  key={project.id + ":" + (chapter?.id ?? "")}
                  state={state}
                  chapter={chapter}
                  onBusy={setChildBusy}
                  onChanged={refresh}
                />
              )}
              {tab === "listen" && state && <StudioListen key={project.id} state={state} chapter={chapter} text={text} onBusy={setChildBusy} onEdit={() => setTab("write")} />}
              {tab === "submission" && state && <StudioSubmission key={project.id} state={state} onBusy={setChildBusy} />}
              {tab === "market" && state && <StudioMarket key={project.id} state={state} onBusy={setChildBusy} onDesign={goal => { setResearchGoal(goal); setWorkshopSeed(undefined); setTab("workshop"); }} />}
              {tab === "design" && state && <StudioDesign key={project.id} state={state} onBusy={setChildBusy} />}
              {tab === "plan-map" && state && <StudioPlanMap key={project.id} project={project} onBusy={setChildBusy} onPlanning={() => onPlanning(project)} />}
              {tab === "relations" && state && <StudioRelations key={project.id} state={state} onBusy={setChildBusy} />}
              {tab === "memory" && state && (
                <StudioMemoryPanel
                  key={project.id + ":" + (explorerFocus?.id ?? "")}
                  initialFocus={
                    explorerFocus?.project_id === project.id
                      ? explorerFocus
                      : undefined
                  }
                  state={state}
                  chapter={chapter}
                  onBusy={setChildBusy}
                  onChanged={refresh}
                />
              )}
              {tab === "preferences" && state && (
                <StudioPreferencePanel
                  state={state}
                  chapter={chapter}
                  details={details}
                  onBusy={setChildBusy}
                  onChanged={refresh}
                />
              )}
              {tab === "writing-rules" && state && (
                <StudioWritingRules
                  key={project.id}
                  project={project}
                  onBusy={setChildBusy}
                />
              )}
              {tab === "book-copy" && state && (
                <StudioBookCopy
                  key={project.id}
                  state={state}
                  onBusy={setChildBusy}
                />
              )}
              {tab === "workshop" && state && (
                <StudioStoryWorkshop
                  key={project.id + researchGoal}
                  initialGoal={researchGoal}
                  seed={
                    workshopSeed?.project_id === project.id
                      ? workshopSeed
                      : undefined
                  }
                  state={state}
                  onBusy={setChildBusy}
                  onChanged={refresh}
                />
              )}
              {tab === "world" && state && (
                <StudioWorld
                  key={project.id}
                  state={state}
                  onBusy={setChildBusy}
                  onChanged={refresh}
                  onWorkshop={(seed) => {
                    setWorkshopSeed(seed);
                    setTab("workshop");
                  }}
                  onExplore={(entity) => {
                    setExplorerFocus({ ...entity, project_id: project.id });
                    setTab("memory");
                  }}
                />
              )}
              {tab === "atlas" && state && (
                <StudioAtlas
                  key={project.id}
                  state={state}
                  onBusy={setChildBusy}
                />
              )}
              {tab === "world-exchange" && state && (
                <StudioWorldExchange
                  key={project.id}
                  state={state}
                  onBusy={setChildBusy}
                  onChanged={refresh}
                />
              )}
              {tab === "refine" && state && (
                <StudioRefinementPanel
                  state={state}
                  onBusy={setChildBusy}
                  onChanged={refresh}
                />
              )}
              {tab === "detection" && state && (
                <StudioDetectionPanel
                  key={project.id}
                  state={state}
                  onBusy={setChildBusy}
                />
              )}
              {tab === "longform" && state && (
                <StudioLongformPanel
                  key={project.id}
                  state={state}
                  onBusy={setChildBusy}
                  onRefresh={refresh}
                />
              )}
              {tab === "research" && state && (
                <StudioResearchPanel
                  key={project.id}
                  state={state}
                  onBusy={setChildBusy}
                />
              )}
              {tab === "longform-evaluation" && state && (
                <StudioLongformEvaluation
                  key={project.id}
                  state={state}
                  onBusy={setChildBusy}
                />
              )}
              {tab === "evaluation" && state && (
                <StudioEvaluationPanel
                  key={project.id}
                  state={state}
                  onBusy={setChildBusy}
                />
              )}
            </>
          )}
          </Suspense>
        </main>
        <aside className="studio-history">
          <h2>
            <Layers size={17} />
            版本与恢复
          </h2>
          <p>每次接受都有操作记录。候选不会替换正式稿。</p>
          {lastAcceptance?.operation === "accept" && (
            <details>
              <summary>撤回最近一次接受</summary>
              <p>
                恢复接受之前的正式版本，保留所有候选和历史。故事记忆需要重新检查。
              </p>
              <label>
                撤回原因
                <textarea
                  value={withdrawReason}
                  maxLength={2000}
                  onChange={(e) => setWithdrawReason(e.target.value)}
                />
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={withdrawConfirmed}
                  onChange={(e) => setWithdrawConfirmed(e.target.checked)}
                />
                确认撤回最近一次接受并保留历史
              </label>
              <button
                disabled={
                  locked || !withdrawConfirmed || !withdrawReason.trim()
                }
                onClick={() =>
                  void action(async () => {
                    if (!details || !chapter) return;
                    await command(`${chapterPath}/withdraw`, {
                      event_id: lastAcceptance.id,
                      base_revision: details.acceptance.base_revision,
                      expected_current_version:
                        details.acceptance.current_version,
                      reason: withdrawReason,
                      request_id: requestId(
                        "withdraw:" + lastAcceptance.id + ":" + withdrawReason,
                      ),
                      author_confirmed: true,
                    });
                    await refresh();
                    await chooseChapter(chapter);
                    setNotice("已撤回最近一次接受，历史版本已保留。");
                  })
                }
              >
                确认撤回接受
              </button>
            </details>
          )}
          {details && (
            <StudioCatalog
              key={chapter?.id}
              items={details.versions.map((value, index) => ({
                id: value.id,
                title: `版本 ${index + 1} · ${versionOrigin(value.created_by)}`,
                position: index + 1,
                value,
              }))}
              selectedId={version?.id}
              label="版本目录"
              disabled={locked}
              onSelect={(item) => void action(() => viewVersion(item.value))}
              renderLabel={(item) => (
                <>
                  版本 {item.position}
                  <small>
                    {details.acceptance.current_version === item.id
                      ? "当前正式稿"
                      : "保留版本"}{" "}
                    · {versionOrigin(item.value.created_by)}
                  </small>
                </>
              )}
            />
          )}
          {!!details?.drafts.length && <h3>可恢复草稿</h3>}
          {details?.drafts
            .filter((d) => d.recoverable)
            .map((value) => (
              <button
                disabled={locked}
                key={value.id}
                onClick={() =>
                  void action(async () => {
                    const preview = await api<{ content: string }>(
                      `${chapterPath}/drafts/${value.id}?edit_seq=${value.ack_seq}`,
                    );
                    setDraft(value);
                    setVersion(undefined);
                    setText(preview.content);
                    setBaseline(preview.content);
                    pending.current = null;
                    setNotice("已读取持久草稿，可继续编辑或恢复为候选。");
                  })
                }
              >
                草稿 · 序号 {value.ack_seq}
                <small>
                  {value.base_conflict ? "原稿已有新版本" : "已保留的草稿"}
                </small>
              </button>
            ))}
        </aside>
      </div>
    </section>
  );
}
