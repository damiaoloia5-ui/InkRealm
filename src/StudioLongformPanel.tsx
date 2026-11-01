import { saveExportFromLink } from "./localFiles";
import { useEffect, useRef, useState } from "react";
import { api, exportText } from "./api";
import { studioBase, uid, type StudioState } from "./studio";
import StudioLongformModel from "./StudioLongformModel";
import StudioSourceProtection, {
  type ProtectedSpan,
} from "./StudioSourceProtection";

type Source = {
  document_id: string;
  version_id: string;
  source_hash: string;
  title: string;
  document_kind: string;
};
type Block = {
  id: string;
  document_id: string;
  start: number;
  end: number;
  content_hash: string;
  preview: string;
  review: unknown;
  edited: boolean;
  protected: { start: number; end: number; exact_quote: string }[];
  warnings: { code: string; detail: string }[];
};
type Coverage = {
  total_blocks: number;
  reviewed: number;
  edited: number;
  join_checked: number;
  reviewed_original_characters: number;
  original_characters: number;
  complete: boolean;
  note: string;
  unreviewed_ranges: unknown[];
};
type Batch = {
  id: string;
  revision: number;
  plan: { title: string; mode: string; goals: string[]; text_type: string };
  blocks: Block[];
  coverage: Coverage;
  assembly_hash: string;
  stale_documents: string[];
  acceptance: unknown;
};
type Detail = Block & {
  text: string;
  context_hash: string;
  revision: number;
  previous_working_context: string;
  following_original_context: string;
  context_note: string;
  can_process: boolean;
};
type Export = {
  status: string;
  coverage: Coverage;
  documents: { document_id: string; text: string; content_hash: string }[];
};

export default function StudioLongformPanel({
  state,
  onBusy,
  onRefresh,
}: {
  state: StudioState;
  onBusy: (value: boolean) => void;
  onRefresh: () => Promise<void>;
}) {
  const base = studioBase(state.project);
  const url = base + "/longform-batches";
  const [sources, setSources] = useState<Source[]>([]);
  const [batches, setBatches] = useState<{ id: string; title: string }[]>([]);
  const [selectedSources, setSelectedSources] = useState<string[]>([]);
  const [protections, setProtections] = useState<
    Record<string, ProtectedSpan[]>
  >({});
  const [title, setTitle] = useState("顺序精修");
  const [type, setType] = useState("novel");
  const [mode, setMode] = useState("style_preserving");
  const [chunk, setChunk] = useState(6000);
  const [goals, setGoals] = useState("保留原意、条件和人物当时所知");
  const [planConfirmed, setPlanConfirmed] = useState("");
  const [batch, setBatch] = useState<Batch>();
  const [detail, setDetail] = useState<Detail>();
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(0);
  const [replacement, setReplacement] = useState("");
  const [editNote, setEditNote] = useState("");
  const [reviewNote, setReviewNote] = useState("");
  const [meaning, setMeaning] = useState(false);
  const [seams, setSeams] = useState(false);
  const [constraints, setConstraints] = useState(false);
  const [moveBefore, setMoveBefore] = useState("");
  const [moveNote, setMoveNote] = useState("");
  const [overall, setOverall] = useState("");
  const [overallNote, setOverallNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [modelBusy, setModelBusy] = useState(false);
  const [resolutions, setResolutions] = useState<Record<string, string>>({});
  const [composing, setComposing] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const requests = useRef(new Map<string, string>());
  const dirty = Boolean(replacement || editNote);
  const locked = busy || composing || modelBusy;
  useEffect(() => {
    onBusy(locked || dirty);
    return () => onBusy(false);
  }, [locked, dirty, onBusy]);
  useEffect(() => {
    let live = true;
    void Promise.all([
      api<Source[]>(base + "/longform-sources"),
      api<{ id: string; title: string }[]>(url),
    ])
      .then(([s, b]) => {
        if (live) {
          setSources(s);
          setBatches(b);
        }
      })
      .catch((e) => {
        if (live) setError(String(e));
      });
    return () => {
      live = false;
    };
  }, [base, url]);
  const plan = {
    title,
    sources: selectedSources
      .map((id) => sources.find((s) => s.version_id === id))
      .filter((s): s is Source => Boolean(s))
      .map((s) => ({
        document_id: s.document_id,
        version_id: s.version_id,
        source_hash: s.source_hash,
        protected: protections[s.version_id] ?? [],
      })),
    text_type: type,
    mode,
    chunk_characters: chunk,
    goals: goals.split("\n").filter((t) => t.trim()),
    confirmed: true,
  };
  const planKey = JSON.stringify(plan);
  const reviewKey = JSON.stringify([
    batch?.id,
    batch?.revision,
    batch?.assembly_hash,
    overallNote,
  ]);
  function request(body: unknown) {
    const key = JSON.stringify(body);
    if (!requests.current.has(key)) requests.current.set(key, uid());
    return requests.current.get(key);
  }
  function cmd() {
    return { expected_revision: batch?.revision, confirmed: true };
  }
  async function act(task: () => Promise<void>) {
    if (locked) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await task();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  function resetEdit() {
    setStart(0);
    setEnd(0);
    setReplacement("");
    setEditNote("");
    setMeaning(false);
    setSeams(false);
    setConstraints(false);
    setReviewNote("");
    setResolutions({});
    setOverall("");
    setMoveBefore("");
    setMoveNote("");
  }
  async function openBatch(id: string, blockId?: string) {
    const result = await api<Batch>(`${url}/${id}`);
    setBatch(result);
    const wanted =
      blockId && result.blocks.some((b) => b.id === blockId)
        ? blockId
        : (result.blocks.find((b) => !b.review) ?? result.blocks[0])?.id;
    setDetail(
      wanted ? await api<Detail>(`${url}/${id}/blocks/${wanted}`) : undefined,
    );
    resetEdit();
  }
  async function mutate(path: string, body: Record<string, unknown>) {
    await api(`${url}/${batch!.id}/${path}`, "POST", {
      ...body,
      request_id: request([batch!.id, path, body]),
    });
    await openBatch(batch!.id, detail?.id);
  }
  const chars = Array.from(detail?.text ?? "");
  const quote = chars.slice(start, end).join("");
  const unavailable =
    !detail?.can_process ||
    Boolean(batch?.acceptance) ||
    Boolean(batch?.stale_documents.length);
  return (
    <section
      className="studio-panel"
      aria-label="批量润色"
      onCompositionStart={() => setComposing(true)}
      onCompositionEnd={() => setComposing(false)}
    >
      <h2>多章与长文精修</h2>
      <p>
        原稿保留，在工作分支逐块修改和回读。前块改动会让相关后块的回读记录失效。可手动编辑，也可运行当前块的模型诊断、修订与原意复核。
      </p>
      {error && (
        <p role="alert" className="error-banner">
          {error}
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
      <details>
        <summary>建立精修批次</summary>
        <fieldset disabled={locked || dirty}>
          <label>
            批次名称
            <input value={title} onChange={(e) => setTitle(e.target.value)} />
          </label>
          <label>
            选择来源版本（多选，按显示顺序处理）
            <select
              multiple
              value={selectedSources}
              onChange={(e) =>
                setSelectedSources(
                  Array.from(e.target.selectedOptions, (o) => o.value),
                )
              }
            >
              {sources.map((s) => (
                <option key={s.version_id} value={s.version_id}>
                  {s.title} ·{" "}
                  {s.document_kind === "chapter" ? "小说章" : "文章"} ·{" "}
                  {s.version_id.slice(0, 8)}
                </option>
              ))}
            </select>
          </label>
          <StudioSourceProtection
            base={base}
            sources={sources.filter((s) =>
              selectedSources.includes(s.version_id),
            )}
            protections={protections}
            onChange={(id, spans) =>
              setProtections((old) => ({ ...old, [id]: spans }))
            }
            onBusy={setBusy}
          />
          <label>
            批次体裁
            <select value={type} onChange={(e) => setType(e.target.value)}>
              <option value="novel">小说</option>
              <option value="essay">随笔</option>
              <option value="commentary">评论</option>
              <option value="exposition">说明文章</option>
            </select>
          </label>
          <label>
            批次修改档位
            <select value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="style_preserving">保留风格精修</option>
              <option value="structure">结构调整（允许移动文本块）</option>
            </select>
          </label>
          <label>
            目标每块字符数
            <input
              type="number"
              min={256}
              max={20000}
              value={chunk}
              onChange={(e) => setChunk(Number(e.target.value))}
            />
          </label>
          <label>
            整稿约束与目标（一行一项）
            <textarea
              value={goals}
              onChange={(e) => setGoals(e.target.value)}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={planConfirmed === planKey}
              onChange={(e) =>
                setPlanConfirmed(e.target.checked ? planKey : "")
              }
            />
            确认来源版本、处理顺序和修改范围
          </label>
          <button
            disabled={
              !title.trim() ||
              !selectedSources.length ||
              planConfirmed !== planKey ||
              !plan.goals.length
            }
            onClick={() =>
              void act(async () => {
                const result = await api<{ id: string }>(url, "POST", {
                  ...plan,
                  request_id: request(["create", plan]),
                });
                setBatches(await api(url));
                await openBatch(result.id);
                setNotice("工作分支已建立，正式稿尚未改变。");
              })
            }
          >
            建立工作分支
          </button>
        </fieldset>
      </details>
      <fieldset disabled={locked || dirty}>
        <label>
          打开精修批次
          <select
            value={batch?.id ?? ""}
            onChange={(e) => {
              const id = e.target.value;
              if (id) void act(() => openBatch(id));
            }}
          >
            <option value="">选择批次</option>
            {batches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.title}
              </option>
            ))}
          </select>
        </label>
        <button
          onClick={() =>
            void act(async () => {
              setSources(await api(base + "/longform-sources"));
              setBatches(await api(url));
              if (batch) await openBatch(batch.id, detail?.id);
            })
          }
        >
          刷新批次进度
        </button>
      </fieldset>
      {batch && (
        <>
          <p>
            已回读 {batch.coverage.reviewed} / {batch.coverage.total_blocks}{" "}
            块；已修改 {batch.coverage.edited} 块；接缝已检查{" "}
            {batch.coverage.join_checked} 块。原文覆盖{" "}
            {batch.coverage.reviewed_original_characters} /{" "}
            {batch.coverage.original_characters} 字符。
          </p>
          <p>{batch.coverage.note}</p>
          {Boolean(batch.stale_documents.length) && (
            <p role="alert">
              正式来源已变化。旧工作分支仍可导出，请以新正式版本重新建立批次。
            </p>
          )}
          {Boolean(batch.acceptance) && (
            <p role="status">本批次已经整体接受，历史版本保留。</p>
          )}
          <label>
            当前文本块
            <select
              disabled={locked || dirty}
              value={detail?.id ?? ""}
              onChange={(e) => {
                const id = e.target.value;
                void act(async () => {
                  setDetail(await api(`${url}/${batch.id}/blocks/${id}`));
                  resetEdit();
                });
              }}
            >
              {batch.blocks.map((b, i) => (
                <option key={b.id} value={b.id}>
                  块 {i + 1} · {b.review ? "已回读" : "待回读"} ·{" "}
                  {b.preview.slice(0, 18)}
                </option>
              ))}
            </select>
          </label>
          {detail && (
            <>
              <details>
                <summary>前文与后文证据</summary>
                <p>{detail.context_note}</p>
                <h4>前文工作稿</h4>
                <pre className="studio-preview">
                  {detail.previous_working_context || "当前没有前文。"}
                </pre>
                <h4>后文只读原稿</h4>
                <pre className="studio-preview">
                  {detail.following_original_context || "当前文档已到末尾。"}
                </pre>
                <p>整稿约束：{batch.plan.goals.join("；")}</p>
              </details>
              <label>
                当前块原文（可选中文字定位修改范围）
                <textarea
                  rows={10}
                  readOnly
                  value={detail.text}
                  onSelect={(e) => {
                    const t = e.currentTarget;
                    if (t.selectionStart !== t.selectionEnd) {
                      setStart(
                        Array.from(t.value.slice(0, t.selectionStart)).length,
                      );
                      setEnd(
                        Array.from(t.value.slice(0, t.selectionEnd)).length,
                      );
                    }
                  }}
                />
              </label>
              {detail.protected.length > 0 && (
                <p>
                  本块保留 {detail.protected.length}{" "}
                  处锁定原文，补丁触及时会拒绝保存。
                </p>
              )}
              {!batch.acceptance && (
                <>
                  <fieldset disabled={locked || unavailable}>
                    <legend>局部修改</legend>
                    <label>
                      修改起点
                      <input
                        type="number"
                        min={0}
                        max={chars.length}
                        value={start}
                        onChange={(e) => setStart(Number(e.target.value))}
                      />
                    </label>
                    <label>
                      修改终点
                      <input
                        type="number"
                        min={0}
                        max={chars.length}
                        value={end}
                        onChange={(e) => setEnd(Number(e.target.value))}
                      />
                    </label>
                    <p>将替换：{quote || "（在起点插入）"}</p>
                    <label>
                      替换文字
                      <textarea
                        value={replacement}
                        onChange={(e) => setReplacement(e.target.value)}
                      />
                    </label>
                    <label>
                      修改说明
                      <input
                        value={editNote}
                        onChange={(e) => setEditNote(e.target.value)}
                      />
                    </label>
                    <button
                      disabled={
                        !editNote.trim() ||
                        start > end ||
                        (start === end && !replacement)
                      }
                      onClick={() =>
                        void act(async () => {
                          await mutate("edits", {
                            ...cmd(),
                            block_id: detail.id,
                            source_hash: detail.content_hash,
                            patches: [
                              { start, end, exact_quote: quote, replacement },
                            ],
                            note: editNote,
                          });
                          setNotice(
                            "修改已保存到工作分支；当前块及相关后块需重新回读。",
                          );
                        })
                      }
                    >
                      保存当前块修改
                    </button>
                  </fieldset>
                  <button
                    disabled={locked || !dirty}
                    onClick={() => {
                      setReplacement("");
                      setEditNote("");
                    }}
                  >
                    放弃未保存的块修改
                  </button>
                  <StudioLongformModel
                    key={`${batch.id}:${detail.id}:${batch.revision}`}
                    state={state}
                    batchId={batch.id}
                    blockId={detail.id}
                    revision={batch.revision}
                    textType={batch.plan.text_type}
                    documentId={detail.document_id}
                    disabled={busy || composing || dirty || unavailable}
                    onBusy={setModelBusy}
                    onApplied={async () => {
                      await openBatch(batch.id, detail.id);
                      setNotice(
                        "AI 建议稿已存入工作分支，请回读当前块与风险说明。",
                      );
                    }}
                  />
                  <fieldset
                    disabled={
                      locked || dirty || unavailable || Boolean(detail.review)
                    }
                  >
                    <legend>回读当前块</legend>
                    {detail.warnings.map((w) => (
                      <label key={w.code}>
                        {w.detail}
                        <textarea
                          aria-label={`风险处理说明 ${w.code}`}
                          value={resolutions[w.code] ?? ""}
                          onChange={(e) =>
                            setResolutions({
                              ...resolutions,
                              [w.code]: e.target.value,
                            })
                          }
                        />
                      </label>
                    ))}
                    <label>
                      <input
                        type="checkbox"
                        checked={meaning}
                        onChange={(e) => setMeaning(e.target.checked)}
                      />
                      已核对原意与事实限定
                    </label>
                    <label>
                      <input
                        type="checkbox"
                        checked={seams}
                        onChange={(e) => setSeams(e.target.checked)}
                      />
                      已核对与前文的接缝
                    </label>
                    <label>
                      <input
                        type="checkbox"
                        checked={constraints}
                        onChange={(e) => setConstraints(e.target.checked)}
                      />
                      已核对整稿约束和后文条件
                    </label>
                    <label>
                      本块回读说明
                      <textarea
                        value={reviewNote}
                        onChange={(e) => setReviewNote(e.target.value)}
                      />
                    </label>
                    <button
                      disabled={
                        !meaning ||
                        !seams ||
                        !constraints ||
                        !reviewNote.trim() ||
                        detail.warnings.some(
                          (w) => !resolutions[w.code]?.trim(),
                        )
                      }
                      onClick={() =>
                        void act(async () => {
                          await mutate("reviews", {
                            ...cmd(),
                            block_id: detail.id,
                            reviewed_hash: detail.content_hash,
                            context_hash: detail.context_hash,
                            meaning_checked: meaning,
                            seams_checked: seams,
                            constraints_checked: constraints,
                            note: reviewNote,
                            resolutions,
                          });
                          setNotice("当前块回读已记录，可以继续下一块。");
                        })
                      }
                    >
                      记录当前块回读
                    </button>
                  </fieldset>
                  {batch.plan.mode === "structure" && (
                    <details>
                      <summary>移动整个文本块</summary>
                      <fieldset
                        disabled={
                          locked ||
                          dirty ||
                          Boolean(batch.stale_documents.length)
                        }
                      >
                        <label>
                          移动到哪个块之前
                          <select
                            value={moveBefore}
                            onChange={(e) => setMoveBefore(e.target.value)}
                          >
                            <option value="">本文档末尾</option>
                            {batch.blocks
                              .filter(
                                (b) =>
                                  b.document_id === detail.document_id &&
                                  b.id !== detail.id,
                              )
                              .map((b) => (
                                <option key={b.id} value={b.id}>
                                  {b.preview.slice(0, 24)}
                                </option>
                              ))}
                          </select>
                        </label>
                        <label>
                          结构移动说明
                          <input
                            value={moveNote}
                            onChange={(e) => setMoveNote(e.target.value)}
                          />
                        </label>
                        <button
                          disabled={!moveNote.trim()}
                          onClick={() =>
                            void act(async () => {
                              await mutate("moves", {
                                ...cmd(),
                                block_id: detail.id,
                                before_block_id: moveBefore || null,
                                note: moveNote,
                              });
                              setMoveBefore("");
                              setMoveNote("");
                              setNotice(
                                "移动已保存，受影响接缝与后块需重新回读。",
                              );
                            })
                          }
                        >
                          保存结构移动
                        </button>
                      </fieldset>
                    </details>
                  )}
                </>
              )}
            </>
          )}
          <fieldset disabled={locked || dirty}>
            <button
              onClick={() =>
                void act(async () => {
                  const result = await api<Export>(`${url}/${batch.id}/export`);
                  const link = document.createElement("a");
                  const blobUrl = URL.createObjectURL(
                    new Blob([JSON.stringify(result, null, 2)], {
                      type: "application/json;charset=utf-8",
                    }),
                  );
                  link.href = blobUrl;
                  link.download = `精修批次-${result.status}.json`;
                  try {
                    await saveExportFromLink(link);
                  } finally {
                    URL.revokeObjectURL(blobUrl);
                  }
                  setNotice(
                    "工作稿与覆盖报告已加密保存到资料柜，未处理范围在报告中保留。",
                  );
                })
              }
            >
              导出工作稿与覆盖报告
            </button>
            <button
              disabled={!detail}
              onClick={() =>
                void act(async () => {
                  const result = await api<Export>(`${url}/${batch.id}/export`);
                  const document = result.documents.find(
                    (d) => d.document_id === detail?.document_id,
                  );
                  if (document)
                    await exportText(
                      `工作稿-${result.coverage.complete ? "已回读" : "未完整回读"}-${document.document_id.slice(0, 8)}`,
                      document.text,
                    );
                  setNotice(
                    "正在保存当前文档工作稿，结果请查看右下角提示；具体已处理范围请一并保留覆盖报告。",
                  );
                })
              }
            >
              导出当前文档正文
            </button>
            {!batch.acceptance && (
              <>
                <label>
                  整体回读说明
                  <textarea
                    value={overallNote}
                    onChange={(e) => setOverallNote(e.target.value)}
                  />
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={overall === reviewKey}
                    onChange={(e) =>
                      setOverall(e.target.checked ? reviewKey : "")
                    }
                  />
                  确认已回读完整批次与全部接缝，接受所列版本
                </label>
                <button
                  disabled={
                    !batch.coverage.complete ||
                    !overallNote.trim() ||
                    overall !== reviewKey
                  }
                  onClick={() =>
                    void act(async () => {
                      await mutate("accept", {
                        ...cmd(),
                        assembly_hash: batch.assembly_hash,
                        overall_checked: true,
                        note: overallNote,
                      });
                      await onRefresh();
                      setSources(await api(base + "/longform-sources"));
                      setNotice(
                        "完整批次已接受；小说记忆会进入重建待办，原稿和工作历史均保留。",
                      );
                    })
                  }
                >
                  接受完整批次
                </button>
              </>
            )}
          </fieldset>
        </>
      )}
    </section>
  );
}
