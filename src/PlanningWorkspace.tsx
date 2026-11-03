import { useEffect, useRef, useState } from "react";
import { isTauri } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  Feather,
  GitBranch,
  Layers,
  Plus,
  Save,
} from "lucide-react";
import { api } from "./api";
import StudioCatalog from "./StudioCatalog";
import { useCompositionGuard } from "./ime";
import WorkflowGuide from "./WorkflowGuide";
import PlanningLongform, { PlanningImpact } from "./PlanningLongform";
import {
  emptyDirection,
  emptyPlan,
  id,
  nodeId,
  readablePlan,
  planProblem,
  type PlanContent,
  type PlanListing,
  type PlanVersion,
  type Project,
  type WorkspaceStatus,
} from "./planning";
import "./planning.css";

type Props = { onBack: () => void; reduced: boolean; hidden: boolean; initialProjectId?: string };
export default function PlanningWorkspace({ onBack, reduced, hidden, initialProjectId }: Props) {
  const [status, setStatus] = useState<WorkspaceStatus>();
  const [projects, setProjects] = useState<Project[]>([]);
  const [project, setProject] = useState<Project>();
  const [listing, setListing] = useState<PlanListing>();
  const [version, setVersion] = useState<PlanVersion>();
  const [content, setContent] = useState<PlanContent>();
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(true);
  const ime = useCompositionGuard();
  const { composing } = ime;
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [view, setView] = useState<"structure" | "read">("structure");
  const [newTitle, setNewTitle] = useState("");
  const [chapterFilter, setChapterFilter] = useState("");
  const [chapterPage, setChapterPage] = useState(0);
  const pendingProject = useRef<
    { title: string; request_id: string } | undefined
  >(undefined);
  const pendingSave = useRef<
    { encoded: string; version_id: string } | undefined
  >(undefined);
  const pendingSelect = useRef<
    { encoded: string; request_id: string } | undefined
  >(undefined);
  const generation = useRef(0);
  const closeProtection = useRef(false);
  const base = project
    ? `/workspace/projects/${project.id}/branches/${project.branch_id}`
    : "";

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result = await api<WorkspaceStatus>("/workspace/status");
        const books =
          result.state === "ready"
            ? await api<Project[]>("/workspace/projects")
            : [];
        if (!cancelled) {
          setStatus(result);
          setProjects(books);
          const selected = books.find(book => book.id === initialProjectId);
          if (selected) {
            const result = await api<PlanListing>(`/workspace/projects/${selected.id}/branches/${selected.branch_id}/plans`);
            if (!cancelled) { setProject(selected); setListing(result); setVersion(result.state.selected ?? undefined); setContent(result.state.selected?.content ?? emptyPlan(selected.title)); }
          }
        }
      } catch (e) {
        if (!cancelled) setError(String(e));
      } finally {
        if (!cancelled) setBusy(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [initialProjectId]);
  useEffect(() => {
    closeProtection.current = dirty || composing || Boolean(busy && content);
    const guard = (event: BeforeUnloadEvent) => {
      if (dirty || composing || (busy && content)) {
        event.preventDefault();
        event.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [dirty, busy, content, composing]);
  useEffect(() => {
    let disposed = false;
    let unlisten: (() => void) | undefined;
    if (isTauri())
      void getCurrentWindow()
        .onCloseRequested((event) => {
          if (closeProtection.current) {
            event.preventDefault();
            setNotice(
              "已拦截关闭。请完成输入，保存候选或放弃本次修改后再关闭墨境。",
            );
          }
        })
        .then((off) => {
          if (disposed) off();
          else unlisten = off;
        });
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, []);

  async function initialize(migrate: boolean) {
    setBusy(true);
    setError("");
    try {
      const result = await api<WorkspaceStatus>(
        "/workspace/initialize",
        "POST",
        { migrate },
      );
      setStatus(result);
      setProjects(await api<Project[]>("/workspace/projects"));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function openProject(book: Project) {
    if (dirty || busy) return;
    const ticket = ++generation.current;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await api<PlanListing>(
        `/workspace/projects/${book.id}/branches/${book.branch_id}/plans`,
      );
      if (ticket !== generation.current) return;
      setProject(book);
      setListing(result);
      setVersion(result.state.selected ?? undefined);
      setContent(result.state.selected?.content ?? emptyPlan(book.title));
      setDirty(false);
      setChapterFilter("");
      setChapterPage(0);
    } catch (e) {
      setError(String(e));
    } finally {
      if (ticket === generation.current) setBusy(false);
    }
  }
  async function createProject(event: React.FormEvent) {
    event.preventDefault();
    if (composing || busy || dirty || !newTitle.trim()) return;
    setBusy(true);
    setError("");
    const title = newTitle.trim();
    if (pendingProject.current?.title !== title)
      pendingProject.current = { title, request_id: id() };
    try {
      const book = await api<Project>(
        "/workspace/projects",
        "POST",
        pendingProject.current,
      );
      setProjects(await api<Project[]>("/workspace/projects"));
      const result = await api<PlanListing>(
        `/workspace/projects/${book.id}/branches/${book.branch_id}/plans`,
      );
      setProject(book);
      setListing(result);
      setVersion(undefined);
      setContent(emptyPlan(book.title));
      setDirty(false);
      setNewTitle("");
      pendingProject.current = undefined;
      setNotice("作品已建立，可以开始构思。");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  function edit(change: (draft: PlanContent) => void) {
    if (!content || busy) return;
    const next = structuredClone(content);
    change(next);
    setContent(next);
    setDirty(true);
    setNotice("");
  }
  async function refreshState() {
    if (!project || busy) return;
    setBusy(true);
    setError("");
    try {
      setListing(await api<PlanListing>(`${base}/plans`));
      setNotice("版本状态已刷新，当前输入已保留。请复核后再保存或选用。");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function save() {
    if (!project || !listing || !content || composing || busy) return;
    const problem = planProblem(content);
    if (problem) {
      setError(problem);
      return;
    }
    const body = {
      parent_id: version?.id ?? null,
      expected_plan_revision: listing.state.revision,
      expected_manuscript_revision: listing.state.manuscript_revision,
      content,
    };
    const encoded = JSON.stringify(body);
    if (pendingSave.current?.encoded !== encoded)
      pendingSave.current = { encoded, version_id: id() };
    setBusy(true);
    setError("");
    try {
      const saved = await api<PlanVersion>(`${base}/plans`, "POST", {
        ...body,
        version_id: pendingSave.current.version_id,
      });
      setVersion(saved);
      setContent(saved.content);
      setDirty(false);
      pendingSave.current = undefined;
      setNotice("候选已保存；选用后才会成为当前规划。");
      setListing(await api<PlanListing>(`${base}/plans`));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function selectPlan() {
    if (!version || !listing || dirty || busy || composing) return;
    const body = {
      version_id: version.id,
      expected_plan_revision: listing.state.revision,
      expected_current_version: listing.state.version_id,
      expected_manuscript_revision: listing.state.manuscript_revision,
      author_confirmed: true,
    };
    const encoded = JSON.stringify(body);
    if (pendingSelect.current?.encoded !== encoded)
      pendingSelect.current = { encoded, request_id: id() };
    setBusy(true);
    setError("");
    try {
      await api(`${base}/plan-selection`, "POST", {
        ...body,
        request_id: pendingSelect.current.request_id,
      });
      setListing(await api<PlanListing>(`${base}/plans`));
      pendingSelect.current = undefined;
      setNotice("已选用这个规划版本。它记录未来安排，不改变已发生的故事。");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function openVersion(versionId: string) {
    if (dirty || busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await api<PlanVersion>(`${base}/plans/${versionId}`);
      setVersion(result);
      setContent(result.content);
      setChapterFilter("");
      setChapterPage(0);
      setNotice("正在查看已保存版本；修改会另存新候选。");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  function discard() {
    if (busy || composing || !project) return;
    setContent(version?.content ?? emptyPlan(project.title));
    setDirty(false);
    setError("");
    setNotice("已还原到打开时的内容。");
  }
  const locked = busy || composing;
  return (
    <section
      className="planning-workspace"
      data-paused={reduced || hidden}
      {...ime.handlers}
    >
      <header className="planning-header">
        <button className="quiet" disabled={dirty || locked} onClick={onBack}>
          <ArrowLeft size={17} />
          返回书库
        </button>
        <div className="planning-brand">
          <Feather size={20} />
          <span>
            灵感与规划<small>INKREALM · STORY ATELIER</small>
          </span>
        </div>
        <span className="planning-save-status" role="status">
          {busy
            ? "正在处理…"
            : composing
              ? "正在输入"
              : dirty
                ? "有未保存修改"
                : version
                  ? "候选已保存"
                  : "从一个念头开始"}
        </span>
      </header>
      {error && (
        <div className="error-banner" role="alert">
          {error}
          <button
            disabled={locked}
            onClick={() =>
              project ? void refreshState() : void initialize(false)
            }
          >
            {project ? "刷新版本状态（保留输入）" : "重新读取"}
          </button>
        </div>
      )}
      {notice && (
        <p className="planning-notice" role="status">
          {notice}
        </p>
      )}
      {status?.state !== "ready" ? (
        <div className="planning-welcome">
          <div className="paper-sculpture" aria-hidden="true">
            <i />
            <i />
            <i />
            <Feather size={52} />
          </div>
          <span className="eyebrow">把脑海里的世界，安放在纸上</span>
          <h1>
            故事开始之前，
            <br />
            <em>先听见它的心跳。</em>
          </h1>
          <p>为方向、故事承诺和章纲保存独立版本。原来的书库与稿件会保留。</p>
          {status?.message && <p role="alert">{status.message}</p>}
          <button
            className="primary"
            disabled={locked}
            onClick={() => void initialize(status?.state === "needs_attention")}
          >
            {status?.state === "needs_attention"
              ? "备份并升级资料库"
              : "建立作品资料库"}
            <ArrowRight size={16} />
          </button>
        </div>
      ) : (
        <div className="planning-layout">
          <aside className="planning-projects">
            <span className="eyebrow">你的故事</span>
            <h2>构思集</h2>
            <div className="planning-project-list">
              <StudioCatalog
                items={projects}
                selectedId={project?.id}
                label="构思作品目录"
                disabled={dirty || locked}
                onSelect={(book) => void openProject(book)}
                renderLabel={(book) => (
                  <>
                    <BookOpen size={17} />
                    <span>{book.title}</span>
                  </>
                )}
              />
            </div>
            <form onSubmit={(event) => void createProject(event)}>
              <label>
                新作品书名
                <input
                  maxLength={200}
                  value={newTitle}
                  disabled={dirty || busy}
                  onChange={(event) => setNewTitle(event.target.value)}
                  placeholder="为这段故事起个名字"
                />
              </label>
              <button
                className="quiet"
                disabled={dirty || locked || !newTitle.trim()}
              >
                <Plus size={16} />
                建立作品
              </button>
            </form>
            <p className="planning-side-note">
              这里保存未来的安排。人物已经经历的事，留在正文与故事记忆中。
            </p>
          </aside>
          {content && project ? (
            <main className="planning-canvas">
              <WorkflowGuide page="planning" />
              <div className="planning-canvas-heading">
                <div>
                  <span className="eyebrow">{project.title}</span>
                  <h1>
                    让故事，<em>生长。</em>
                  </h1>
                </div>
                <div className="planning-view-switch" aria-label="规划视图">
                  <button
                    className={view === "structure" ? "selected" : ""}
                    onClick={() => setView("structure")}
                    disabled={locked}
                  >
                    <Layers size={16} />
                    结构
                  </button>
                  <button
                    className={view === "read" ? "selected" : ""}
                    onClick={() => setView("read")}
                    disabled={locked}
                  >
                    <BookOpen size={16} />
                    连读
                  </button>
                </div>
              </div>
              <div className="planning-toolbar">
                <button
                  className="primary"
                  disabled={locked || (!dirty && Boolean(version))}
                  onClick={() => void save()}
                >
                  <Save size={16} />
                  保存为候选
                </button>
                <button
                  className="quiet"
                  disabled={
                    locked ||
                    dirty ||
                    !version ||
                    listing?.state.version_id === version.id
                  }
                  onClick={() => void selectPlan()}
                >
                  <Check size={16} />
                  {version && listing?.state.version_id === version.id
                    ? "当前选用"
                    : "选用此规划"}
                </button>
                {dirty && (
                  <button className="quiet" disabled={locked} onClick={discard}>
                    放弃未保存修改
                  </button>
                )}
              </div>
              {dirty && (
                <p className="planning-inline-note">
                  保存或放弃本次修改后，可切换作品或返回书库。
                </p>
              )}
              {view === "read" ? (
                <article className="planning-reading">
                  <span className="eyebrow">同一份规划 · 连续阅读</span>
                  <pre>{readablePlan(content)}</pre>
                </article>
              ) : (
                <div className="planning-sheets">
                  <section className="planning-sheet">
                    <div className="sheet-number">01 / 故事的约定</div>
                    <label>
                      规划标题
                      <input
                        value={content.title}
                        disabled={busy}
                        onChange={(e) =>
                          edit((p) => {
                            p.title = e.target.value;
                          })
                        }
                      />
                    </label>
                    <label>
                      为谁写这个故事
                      <textarea
                        rows={2}
                        value={content.audience}
                        disabled={busy}
                        onChange={(e) =>
                          edit((p) => {
                            p.audience = e.target.value;
                          })
                        }
                        placeholder="他们期待怎样的情绪、冲突与阅读体验？"
                      />
                    </label>
                  </section>
                  {content.directions.map((direction, index) => (
                    <section
                      key={direction.id}
                      className={`planning-sheet direction-sheet ${content.chosen_direction_id === direction.id ? "chosen" : ""}`}
                    >
                      <div className="sheet-number">
                        方向 {String(index + 1).padStart(2, "0")}{" "}
                        <button
                          className="quiet"
                          disabled={
                            locked ||
                            content.chosen_direction_id === direction.id
                          }
                          onClick={() =>
                            edit((p) => {
                              p.chosen_direction_id = direction.id;
                            })
                          }
                        >
                          {content.chosen_direction_id === direction.id
                            ? "已选故事方向"
                            : "选作故事方向"}
                        </button>
                      </div>
                      {(
                        [
                          ["title", "方向名称"],
                          ["premise", "一个具体的前提"],
                          ["reader_promise", "读者为什么愿意追下去"],
                          ["central_conflict", "人物之间真正争夺什么"],
                          ["emotional_cost", "选择会让谁付出什么代价"],
                        ] as const
                      ).map(([key, label]) => (
                        <label key={key}>
                          {label}
                          <textarea
                            rows={key === "title" ? 1 : 2}
                            value={direction[key]}
                            disabled={busy}
                            onChange={(e) =>
                              edit((p) => {
                                p.directions[index][key] = e.target.value;
                              })
                            }
                          />
                        </label>
                      ))}
                      {content.directions.length > 1 &&
                        content.chosen_direction_id !== direction.id && (
                          <button
                            className="quiet"
                            disabled={locked}
                            onClick={() =>
                              edit((p) => {
                                p.directions.splice(index, 1);
                              })
                            }
                          >
                            移除这个未选方向
                          </button>
                        )}
                    </section>
                  ))}
                  <button
                    className="planning-add"
                    disabled={locked || content.directions.length >= 5}
                    onClick={() =>
                      edit((p) => {
                        p.directions.push(emptyDirection());
                      })
                    }
                  >
                    <Plus size={16} />
                    再想一个方向
                  </button>
                  <section className="planning-sheet">
                    <div className="sheet-number">02 / 故事如何展开</div>
                    <p className="planning-inline-note">
                      先选定方向，再从人物行动与后果展开总纲。
                    </p>
                    {content.arcs.map((arc, index) => (
                      <div className="planning-arc" key={arc.id}>
                        <label>
                          事件弧名称
                          <input
                            value={arc.title}
                            disabled={busy}
                            onChange={(e) =>
                              edit((p) => {
                                p.arcs[index].title = e.target.value;
                              })
                            }
                          />
                        </label>
                        <label>
                          连贯总纲
                          <textarea
                            rows={4}
                            value={arc.narrative}
                            disabled={busy}
                            onChange={(e) =>
                              edit((p) => {
                                p.arcs[index].narrative = e.target.value;
                              })
                            }
                          />
                        </label>
                        <label>
                          改变人物选择的转折（一行一个）
                          <textarea
                            value={arc.turning_points.join("\n")}
                            disabled={busy}
                            onChange={(e) =>
                              edit((p) => {
                                p.arcs[index].turning_points =
                                  e.target.value.split("\n");
                              })
                            }
                          />
                        </label>
                        <button
                          className="quiet"
                          disabled={
                            locked ||
                            content.chapters.some(
                              (chapter) => chapter.arc_id === arc.id,
                            ) ||
                            Boolean(
                              content.longform?.volumes.some((v) =>
                                v.arc_ids.includes(arc.id),
                              ),
                            )
                          }
                          onClick={() =>
                            edit((p) => {
                              p.arcs.splice(index, 1);
                            })
                          }
                        >
                          移除这个空闲事件弧
                        </button>
                      </div>
                    ))}
                    <button
                      className="quiet"
                      disabled={
                        locked ||
                        !content.chosen_direction_id ||
                        content.arcs.length >= 256
                      }
                      onClick={() =>
                        edit((p) => {
                          p.arcs.push({
                            id: nodeId("arc"),
                            title: "",
                            narrative: "",
                            turning_points: [""],
                          });
                        })
                      }
                    >
                      <Plus size={16} />
                      添加事件弧
                    </button>
                  </section>
                  <PlanningLongform
                    content={content}
                    locked={locked}
                    edit={edit}
                  />
                  <PlanningImpact
                    base={base}
                    version={version?.id}
                    baseline={listing?.state.version_id}
                    disabled={dirty || locked}
                  />
                  <section className="planning-sheet" aria-label="章纲导航">
                    <h2>章纲导航</h2>
                    <label>
                      按卷或事件弧筛选
                      <select
                        value={chapterFilter}
                        disabled={locked}
                        onChange={(e) => {
                          setChapterFilter(e.target.value);
                          setChapterPage(0);
                        }}
                      >
                        <option value="">全部章纲</option>
                        {content.longform?.volumes.map((v) => (
                          <option key={v.id} value={v.id}>
                            卷 · {v.title || "未命名"}
                          </option>
                        ))}
                        {content.arcs.map((a) => (
                          <option key={a.id} value={a.id}>
                            事件弧 · {a.title || "未命名"}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      章纲页码（每页二十章）
                      <input
                        type="number"
                        min={1}
                        max={100}
                        value={chapterPage + 1}
                        disabled={locked}
                        onChange={(e) =>
                          setChapterPage(
                            Math.max(
                              0,
                              Math.min(99, Number(e.target.value) - 1),
                            ),
                          )
                        }
                      />
                    </label>
                    <p>
                      当前规划共 {content.chapters.length}{" "}
                      章。空白页可返回第一页或切换筛选。
                    </p>
                  </section>
                  {content.chapters
                    .map((chapter, index) => ({ chapter, index }))
                    .filter(
                      ({ chapter }) =>
                        !chapterFilter ||
                        chapter.arc_id === chapterFilter ||
                        Boolean(
                          content.longform?.volumes.some(
                            (v) =>
                              v.id === chapterFilter &&
                              v.arc_ids.includes(chapter.arc_id),
                          ),
                        ),
                    )
                    .slice(chapterPage * 20, chapterPage * 20 + 20)
                    .map(({ chapter, index }) => (
                      <section
                        className="planning-sheet chapter-sheet"
                        key={chapter.id}
                      >
                        <div className="sheet-number">
                          第 {chapter.position} 章 / 章纲
                          {index === content.chapters.length - 1 && (
                            <button
                              className="quiet"
                              disabled={
                                locked ||
                                Boolean(
                                  content.longform?.subplots.some((s) =>
                                    s.triggers.some(
                                      (t) =>
                                        t.chapter_id === chapter.id ||
                                        t.setup_chapter_ids.includes(
                                          chapter.id,
                                        ),
                                    ),
                                  ),
                                )
                              }
                              onClick={() =>
                                edit((p) => {
                                  p.chapters.pop();
                                })
                              }
                            >
                              移除末章规划
                            </button>
                          )}
                        </div>
                        <label>
                          章位
                          <input
                            type="number"
                            min={1}
                            max={100000}
                            value={chapter.position}
                            disabled={busy}
                            onChange={(e) =>
                              edit((p) => {
                                p.chapters[index].position = Number(
                                  e.target.value,
                                );
                                p.chapters.sort(
                                  (a, b) => a.position - b.position,
                                );
                              })
                            }
                          />
                        </label>
                        <label>
                          依赖章纲（可多选）
                          <select
                            multiple
                            value={chapter.depends_on}
                            disabled={busy}
                            onChange={(e) =>
                              edit((p) => {
                                p.chapters[index].depends_on = Array.from(
                                  e.target.selectedOptions,
                                  (o) => o.value,
                                );
                              })
                            }
                          >
                            {content.chapters
                              .filter((c) => c.position < chapter.position)
                              .map((c) => (
                                <option key={c.id} value={c.id}>
                                  第 {c.position} 章 · {c.title}
                                </option>
                              ))}
                          </select>
                        </label>
                        <label>
                          章节标题
                          <input
                            value={chapter.title}
                            disabled={busy}
                            onChange={(e) =>
                              edit((p) => {
                                p.chapters[index].title = e.target.value;
                              })
                            }
                          />
                        </label>
                        <label>
                          所属事件弧
                          <select
                            value={chapter.arc_id}
                            disabled={busy}
                            onChange={(e) =>
                              edit((p) => {
                                p.chapters[index].arc_id = e.target.value;
                              })
                            }
                          >
                            {content.arcs.map((arc) => (
                              <option key={arc.id} value={arc.id}>
                                {arc.title || "未命名事件弧"}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label>
                          这一章发生的变化
                          <textarea
                            rows={3}
                            value={chapter.narrative}
                            disabled={busy}
                            onChange={(e) =>
                              edit((p) => {
                                p.chapters[index].narrative = e.target.value;
                              })
                            }
                          />
                        </label>
                        <label>
                          动作、对话意图与心理转折（一行一个）
                          <textarea
                            rows={4}
                            value={chapter.scene_beats.join("\n")}
                            disabled={busy}
                            onChange={(e) =>
                              edit((p) => {
                                p.chapters[index].scene_beats =
                                  e.target.value.split("\n");
                              })
                            }
                          />
                        </label>
                      </section>
                    ))}
                  <button
                    className="planning-add"
                    disabled={
                      locked ||
                      !content.arcs.length ||
                      content.chapters.length >= 2000
                    }
                    onClick={() =>
                      edit((p) => {
                        const previous = p.chapters.at(-1);
                        p.chapters.push({
                          id: nodeId("chapter"),
                          position: (previous?.position ?? 0) + 1,
                          arc_id: p.arcs[0].id,
                          title: "",
                          narrative: "",
                          scene_beats: [""],
                          depends_on: previous ? [previous.id] : [],
                        });
                      })
                    }
                  >
                    <Plus size={16} />
                    添加近期章纲
                  </button>
                  <section className="planning-sheet">
                    <div className="sheet-number">03 / 留住边界与疑问</div>
                    {content.story_units?.map((binding) => (
                      <details key={binding.unit.id}>
                        <summary>
                          剧情单元 · {binding.unit.title}（仅规划）
                        </summary>
                        <p>对应章纲：{binding.chapter_ids.join("、")}</p>
                        <p>{binding.unit.goal}</p>
                        <p>{binding.unit.carry_in}</p>
                        <p>{binding.unit.carry_out}</p>
                        <p>
                          副本完整结构与变体在创作室的“设计剧情”中编辑。已有正文不会随规划修改。
                        </p>
                      </details>
                    ))}
                    {content.adaptation_notes?.map((note, index) => (
                      <details key={`${note.release_id}:${note.case_id}`}>
                        <summary>原创借鉴说明 · {note.case_id}</summary>
                        <p>
                          案例版本 {note.release_id}
                          。这是外部写法参考，不是本作已发生的事实。
                        </p>
                        {(
                          [
                            ["mechanism_used", "借鉴的机制"],
                            [
                              "original_change",
                              "本作重新设计的动机、选择与后果",
                            ],
                            ["limitation", "适用边界"],
                          ] as const
                        ).map(([key, label]) => (
                          <label key={key}>
                            {label}
                            <textarea
                              value={note[key]}
                              disabled={busy}
                              maxLength={4000}
                              onChange={(e) =>
                                edit((p) => {
                                  p.adaptation_notes![index][key] =
                                    e.target.value;
                                })
                              }
                            />
                          </label>
                        ))}
                      </details>
                    ))}
                    <label>
                      不能丢的约定（一行一条）
                      <textarea
                        rows={3}
                        value={content.protected_constraints.join("\n")}
                        disabled={busy}
                        onChange={(e) =>
                          edit((p) => {
                            p.protected_constraints = e.target.value
                              ? e.target.value.split("\n")
                              : [];
                          })
                        }
                      />
                    </label>
                    <label>
                      还没想明白的事（一行一条）
                      <textarea
                        rows={3}
                        value={content.unresolved.join("\n")}
                        disabled={busy}
                        onChange={(e) =>
                          edit((p) => {
                            p.unresolved = e.target.value
                              ? e.target.value.split("\n")
                              : [];
                          })
                        }
                      />
                    </label>
                  </section>
                </div>
              )}
            </main>
          ) : (
            <main className="planning-empty">
              <div className="paper-sculpture" aria-hidden="true">
                <i />
                <i />
                <i />
                <Feather size={52} />
              </div>
              <h1>给念头，一个落点。</h1>
              <p>选一部作品，或从左侧建立一个新故事。</p>
            </main>
          )}
          <aside className="planning-history">
            <span className="eyebrow">留下每一次可能</span>
            <h2>
              <GitBranch size={18} />
              规划版本
            </h2>
            {listing?.versions.length ? (
              <StudioCatalog
                key={project?.id}
                items={[...listing.versions].reverse().map((item, index) => ({
                  ...item,
                  title: `版本 ${listing.versions.length - index}`,
                  position: listing.versions.length - index,
                }))}
                selectedId={version?.id}
                label="规划版本目录"
                disabled={dirty || locked}
                onSelect={(item) => void openVersion(item.id)}
                renderLabel={(item) => (
                  <>
                    <span>
                      {item.title}
                      {item.id === listing.state.version_id && (
                        <b> · 当前选用</b>
                      )}
                    </span>
                    <small>
                      {new Date(item.created_at).toLocaleString("zh-CN")}
                    </small>
                  </>
                )}
              />
            ) : (
              <p>每次保存都会留下一份候选，旧版本始终保留。</p>
            )}
            <p className="planning-side-note">
              可在创作室准备并运行模型规划，再回到这里审阅、编辑与选用；远期规划不等于正文事实。
            </p>
          </aside>
        </div>
      )}
    </section>
  );
}
