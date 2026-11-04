import { saveExportFromLink } from "./localFiles";
import PlainError from "./PlainError";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { studioBase, uid, type StudioState } from "./studio";
import StudioResearchSchedule from "./StudioResearchSchedule";
import StudioResearchCases, {
  type ResearchSelection,
} from "./StudioResearchCases";
import StudioResearchAnalysis from "./StudioResearchAnalysis";
import StudioHotspots from "./StudioHotspots";
import StudioResearchFiles from "./StudioResearchFiles";
import StudioSourceOutlines from "./StudioSourceOutlines";
import StudioLocalResearch from "./StudioLocalResearch";
import StudioFolderLearning from "./StudioFolderLearning";

type Book = {
  id: string;
  title: string;
  author: string;
  saved: number;
  total: number;
};
type Snapshot = {
  id: string;
  title: string;
  author: string;
  captured_at: string;
  snapshot_id: string;
  saved_chapters: number;
  missing_chapters: number | null;
  nonspace_characters: number;
  analysis_allowed: boolean;
  remote_processing_allowed: boolean;
  withdrawn: boolean;
};
type Detail = Snapshot & {
  evaluation_reserved?: boolean;
  chapters: {
    chapter_id: string;
    ordinal: number;
    title: string;
    text_sha256: string;
  }[];
};
type Listing = { total: number; offset: number; items: Snapshot[] };
type Page = {
  chapter_id: string;
  text: string;
  start: number;
  end: number;
  total: number;
  text_sha256: string;
};

export default function StudioResearchPanel({
  state,
  onBusy,
}: {
  state: StudioState;
  onBusy: (v: boolean) => void;
}) {
  const base = `${studioBase(state.project)}/research`;
  const [database, setDatabase] = useState("");
  const [sourcePath, setSourcePath] = useState("");
  const [books, setBooks] = useState<Book[]>([]);
  const [book, setBook] = useState("");
  const [analysis, setAnalysis] = useState(false);
  const [remote, setRemote] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [list, setList] = useState<Listing>({ total: 0, offset: 0, items: [] });
  const [selected, setSelected] = useState<Detail>();
  const [chapter, setChapter] = useState("");
  const [page, setPage] = useState<Page>();
  const [reason, setReason] = useState("");
  const [withdrawConfirmed, setWithdrawConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [fileLocked, setFileLocked] = useState(false);
  const [outlineLocked, setOutlineLocked] = useState(false);
  const [learningRevision, setLearningRevision] = useState(0);
  const [folderLocked, setFolderLocked] = useState(false);
  const folderBusy = useCallback(
    (value: boolean) => {
      setFolderLocked(value);
      setBusy(value);
      onBusy(value);
    },
    [onBusy],
  );
  const [outlineSelection, setOutlineSelection] =
    useState<ResearchSelection | null>(null);
  const outlineBusy = useCallback(
    (value: boolean) => {
      setOutlineLocked(value);
      setBusy(value);
      onBusy(value);
    },
    [onBusy],
  );
  const fileBusy = useCallback(
    (value: boolean) => {
      setFileLocked(value);
      setBusy(value);
      onBusy(value);
    },
    [onBusy],
  );
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const requests = useRef(new Map<string, string>());
  function requestId(payload: unknown) {
    const key = JSON.stringify(payload);
    let id = requests.current.get(key);
    if (!id) {
      id = uid();
      requests.current.set(key, id);
    }
    return id;
  }
  async function refresh(offset = 0) {
    setList(await api<Listing>(`${base}/snapshots?offset=${offset}`));
  }
  useEffect(() => {
    let stopped = false;
    void api<Listing>(`${base}/snapshots`)
      .then((v) => {
        if (!stopped) setList(v);
      })
      .catch((e) => {
        if (!stopped) setError(String(e));
      });
    return () => {
      stopped = true;
    };
  }, [base]);
  async function act(fn: () => Promise<void>) {
    setBusy(true);
    onBusy(true);
    setError("");
    setNotice("");
    try {
      await fn();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }
  async function open(id: string) {
    const value = await api<Detail>(`${base}/snapshots/${id}`);
    setSelected(value);
    setChapter("");
    setPage(undefined);
    setOutlineSelection(null);
    setReason("");
    setWithdrawConfirmed(false);
  }
  async function read(start: number) {
    if (selected && chapter)
      setPage(
        await api<Page>(
          `${base}/snapshots/${selected.id}/chapter?chapter_id=${encodeURIComponent(chapter)}&start=${start}`,
        ),
      );
  }
  return (
    <section className="studio-panel">
      <h2>作品资料</h2>
      <p>
        从 OpenNovel 本地书库保存参考作品。原文留在独立资料区，供后续研究使用。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <StudioFolderLearning
        base={studioBase(state.project)}
        disabled={busy && !folderLocked}
        onBusy={folderBusy}
        onChanged={async () => {
          setLearningRevision((value) => value + 1);
          await refresh();
        }}
      />
      <StudioLocalResearch
        base={base}
        source={selected}
        disabled={busy}
        onBusy={(v) => {
          setBusy(v);
          onBusy(v);
        }}
        onSelect={async (selection) => {
          await open(selection.snapshot_id);
          setChapter(selection.chapter_id);
          setPage(
            await api<Page>(
              `${base}/snapshots/${selection.snapshot_id}/chapter?chapter_id=${encodeURIComponent(selection.chapter_id)}&start=${selection.start}&limit=${selection.end - selection.start}`,
            ),
          );
        }}
      />
      <StudioResearchFiles
        base={base}
        disabled={busy && !fileLocked}
        onBusy={fileBusy}
        onImported={async (id) => {
          setList(await api<Listing>(`${base}/snapshots`));
          await open(id);
        }}
      />
      <fieldset disabled={busy}>
        <legend>取得固定资料</legend>
        <label>
          OpenNovel 书库路径
          <input
            value={database}
            placeholder="填写本地 library.db 的完整路径"
            onChange={(e) => {
              setDatabase(e.target.value);
              setBooks([]);
              setBook("");
              setConfirmed(false);
            }}
          />
        </label>
        <button
          disabled={!database.trim()}
          onClick={() =>
            void act(async () => {
              setBooks([]);
              setBook("");
              setConfirmed(false);
              const value = await api<Book[]>(
                `${base}/opennovel/books`,
                "POST",
                { database },
              );
              setBooks(value);
              setSourcePath(database);
              if (!value.length) setNotice("这份书库尚无作品。");
            })
          }
        >
          读取来源目录
        </button>
        {books.length > 0 && (
          <>
            <label>
              来源作品
              <select
                value={book}
                onChange={(e) => {
                  setBook(e.target.value);
                  setConfirmed(false);
                }}
              >
                <option value="">选择作品</option>
                {books.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.title} · {b.author || "作者未知"} · 已存 {b.saved}/
                    {b.total} 章
                  </option>
                ))}
              </select>
            </label>
            <label>
              <input
                type="checkbox"
                checked={analysis}
                onChange={(e) => {
                  setAnalysis(e.target.checked);
                  if (!e.target.checked) setRemote(false);
                  setConfirmed(false);
                }}
              />
              我有权将选定正文用于本地研究
            </label>
            <label>
              <input
                type="checkbox"
                checked={remote}
                disabled={!analysis}
                onChange={(e) => {
                  setRemote(e.target.checked);
                  setConfirmed(false);
                }}
              />
              同时允许后续模型分析使用远端服务
            </label>
            <p>
              两项均未勾选时只归档。保存原件副本不会调用模型；以后调用仍受账户和预算控制。
            </p>
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              确认选定作品和使用范围，保存当前目录及已取得正文
            </label>
            <button
              disabled={!book || !confirmed || database !== sourcePath}
              onClick={() =>
                void act(async () => {
                  const payload = {
                    database,
                    local_book_id: book,
                    analysis_allowed: analysis,
                    remote_processing_allowed: remote,
                    confirmed,
                  };
                  const result = await api<{ id: string; reused: boolean }>(
                    `${base}/opennovel/capture`,
                    "POST",
                    { ...payload, request_id: requestId(payload) },
                  );
                  await refresh();
                  await open(result.id);
                  requests.current.delete(JSON.stringify(payload));
                  setNotice(
                    result.reused
                      ? "相同内容的固定原件副本已存在，已打开。"
                      : "固定原件副本已保存，可在重启后继续查看。",
                  );
                })
              }
            >
              保存资料原件副本
            </button>
          </>
        )}
      </fieldset>
      <StudioResearchSchedule
        url={`${studioBase(state.project)}/research-schedule`}
        selected={
          book && sourcePath
            ? {
                database: sourcePath,
                local_book_id: book,
                analysis_allowed: analysis,
                remote_processing_allowed: remote,
              }
            : null
        }
        disabled={busy}
        onBusy={(v) => {
          setBusy(v);
          onBusy(v);
        }}
        onCollected={() => refresh()}
      />
      <h3>已保存资料（{list.total}）</h3>
      <button
        disabled={busy}
        onClick={() => void act(() => refresh(list.offset))}
      >
        刷新资料
      </button>
      {list.items.map((s) => (
        <div key={s.id} className="studio-card">
          <button disabled={busy} onClick={() => void act(() => open(s.id))}>
            {s.title} · {s.withdrawn ? "已撤回" : "查看原件副本"} ·{" "}
            {s.snapshot_id.slice(0, 8)}
          </button>
          <p>
            已存 {s.saved_chapters} 章；
            {s.missing_chapters == null
              ? "来源缺章数未知"
              : `来源目录缺 ${s.missing_chapters} 章`}
            ；非空白字符 {s.nonspace_characters}。
          </p>
          <p>{new Date(s.captured_at).toLocaleString()} · 完结状态未知</p>
        </div>
      ))}
      {list.total > 50 && (
        <div className="studio-actions">
          <button
            disabled={busy || list.offset === 0}
            onClick={() =>
              void act(() => refresh(Math.max(0, list.offset - 50)))
            }
          >
            上一页资料
          </button>
          <button
            disabled={busy || list.offset + 50 >= list.total}
            onClick={() => void act(() => refresh(list.offset + 50))}
          >
            下一页资料
          </button>
        </div>
      )}
      {selected && (
        <fieldset disabled={busy}>
          <legend>{selected.title} · 固定原件副本</legend>
          {selected.evaluation_reserved && (
            <p>这部作品已固定用于长篇效果测试，不能再用于日常研究调参。</p>
          )}
          <p>
            来源目录尚未证明完整，不能据此声称已取得全书。正文缺失处不补写。
          </p>
          <p>
            {selected.withdrawn
              ? "已撤回：保留原件供核对，不能用于新分析。"
              : `本地研究：${selected.analysis_allowed ? "允许" : "未允许"}；远端处理：${selected.remote_processing_allowed ? "允许" : "未允许"}。`}
          </p>
          <details>
            <summary>原件校验信息（排查时使用）</summary>
            <p style={{ overflowWrap: "anywhere" }}>{selected.snapshot_id}</p>
          </details>
          <label>
            资料章节
            <select
              value={chapter}
              onChange={(e) => {
                setChapter(e.target.value);
                setPage(undefined);
                setOutlineSelection(null);
              }}
            >
              <option value="">选择已保存章节</option>
              {selected.chapters.map((c) => (
                <option value={c.chapter_id} key={c.chapter_id}>
                  {c.ordinal} · {c.title}
                </option>
              ))}
            </select>
          </label>
          <button disabled={!chapter} onClick={() => void act(() => read(0))}>
            读取原件副本正文
          </button>
          {page && (
            <>
              <p>
                正文位置 {page.start}–{page.end} / {page.total}（按 Unicode
                字符计）
              </p>
              <textarea
                aria-label="资料原文"
                readOnly
                value={page.text}
                rows={12}
              />
              <button
                disabled={page.start === 0}
                onClick={() =>
                  void act(() => read(Math.max(0, page.start - 20000)))
                }
              >
                上一段正文
              </button>
              <button
                disabled={page.end >= page.total}
                onClick={() => void act(() => read(page.end))}
              >
                下一段正文
              </button>
            </>
          )}
          <button
            onClick={() =>
              void act(async () => {
                const value = await api<unknown>(
                  `${base}/snapshots/${selected.id}/export`,
                );
                const url = URL.createObjectURL(
                  new Blob([JSON.stringify(value, null, 2)], {
                    type: "application/json;charset=utf-8",
                  }),
                );
                const link = document.createElement("a");
                link.href = url;
                link.download = `${selected.title.replace(/[<>:"/\\|?*]/g, "_")}-资料原件副本-${selected.snapshot_id.slice(0, 8)}.json`;
                void saveExportFromLink(link).catch(() => {});
                setTimeout(() => URL.revokeObjectURL(url), 1000);
              })
            }
          >
            导出完整资料记录
          </button>
          {!selected.withdrawn && (
            <details>
              <summary>撤回后续研究使用</summary>
              <label>
                撤回原因
                <textarea
                  value={reason}
                  maxLength={4000}
                  onChange={(e) => {
                    setReason(e.target.value);
                    setWithdrawConfirmed(false);
                  }}
                />
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={withdrawConfirmed}
                  onChange={(e) => setWithdrawConfirmed(e.target.checked)}
                />
                确认停用这份原件副本的后续分析
              </label>
              <button
                disabled={!reason.trim() || !withdrawConfirmed}
                onClick={() =>
                  void act(async () => {
                    const payload = { reason, confirmed: withdrawConfirmed };
                    await api(
                      `${base}/snapshots/${selected.id}/withdraw`,
                      "POST",
                      {
                        ...payload,
                        request_id: requestId({ id: selected.id, ...payload }),
                      },
                    );
                    await open(selected.id);
                    await refresh(list.offset);
                    setNotice("已撤回后续研究使用，原件和历史记录保留。");
                  })
                }
              >
                撤回资料使用
              </button>
            </details>
          )}
        </fieldset>
      )}
      <StudioResearchAnalysis
        base={studioBase(state.project)}
        disabled={busy}
        onBusy={(v) => {
          setBusy(v);
          onBusy(v);
        }}
      />
      <StudioSourceOutlines
        base={studioBase(state.project)}
        snapshot={selected}
        disabled={busy && !outlineLocked}
        onBusy={outlineBusy}
        onPattern={setOutlineSelection}
      />
      <StudioHotspots
        base={studioBase(state.project)}
        disabled={busy}
        onBusy={(v) => {
          setBusy(v);
          onBusy(v);
        }}
      />
      {outlineSelection && (
        <p>
          写法提炼已关联拆书检查点。
          <button disabled={busy} onClick={() => setOutlineSelection(null)}>
            改用上方手选原文
          </button>
        </p>
      )}
      <StudioResearchCases
        refreshKey={learningRevision}
        base={studioBase(state.project)}
        disabled={busy}
        selection={
          outlineSelection ??
          (selected && page
            ? {
                snapshot_id: selected.id,
                chapter_id: page.chapter_id,
                start: page.start,
                end: page.end,
              }
            : null)
        }
        onBusy={(v) => {
          setBusy(v);
          onBusy(v);
        }}
      />
    </section>
  );
}
