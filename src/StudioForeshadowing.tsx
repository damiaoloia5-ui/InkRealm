import PlainError from "./PlainError";
import { useEffect, useState } from "react";
import { api } from "./api";
import { studioBase, uid, type ChapterState, type StudioState } from "./studio";

type Anchor = {
  chapter_id: string;
  version_id: string;
  text_hash: string;
  start: number;
  end: number;
  exact_quote: string;
};
type RecordInput = {
  request_id: string;
  tracking_id: string;
  parent_id: string | null;
  base_revision: number;
  title: string;
  status: string;
  setups: Anchor[];
  payoffs: Anchor[];
  first_chapter: number | null;
  last_chapter: number | null;
  reviewer: string;
  note: string;
  confirmed: boolean;
};
type Item = {
  tracking_id: string;
  version_id: string;
  title: string;
  status: string;
  created_at: string;
  first_chapter: number | null;
  last_chapter: number | null;
  needs_review: boolean;
  outside_window: boolean;
  setup_count: number;
  payoff_count: number;
  request: RecordInput;
  evidence: {
    role: string;
    source: Anchor;
    current: boolean;
    chapter_title?: string;
    error?: string;
  }[];
};
type Listing = {
  items: Item[];
  offset: number;
  total: number;
  base_revision: number;
};
type Detail = {
  current: Item;
  history: Item[];
  offset: number;
  total: number;
  base_revision: number;
};
type Source = {
  chapter_id: string;
  version_id: string;
  text_hash: string;
  content: string;
};
const labels: Record<string, string> = {
  planned: "计划中",
  open: "已设置",
  partial: "作者标记部分回收",
  resolved: "作者标记已回收",
  abandoned: "已放弃",
};
const fresh = (revision: number): RecordInput => ({
  request_id: uid(),
  tracking_id: uid(),
  parent_id: null,
  base_revision: revision,
  title: "",
  status: "planned",
  setups: [],
  payoffs: [],
  first_chapter: null,
  last_chapter: null,
  reviewer: "作者",
  note: "",
  confirmed: false,
});

// DOM selections count UTF-16 units and normalize CR/CRLF; stored evidence counts original Unicode characters.
export function originalOffset(text: string, domOffset: number): number | null {
  let units = 0,
    points = 0;
  const chars = Array.from(text);
  for (let i = 0; i < chars.length; i++) {
    if (units === domOffset) return points;
    const crlf = chars[i] === "\r" && chars[i + 1] === "\n";
    units += chars[i] === "\r" ? 1 : chars[i].length;
    points += crlf ? 2 : 1;
    if (crlf) i++;
    if (units > domOffset) return null;
  }
  return units === domOffset ? points : null;
}

export default function StudioForeshadowing({
  state,
  onBusy,
}: {
  state: StudioState;
  onBusy: (value: boolean) => void;
}) {
  const base = studioBase(state.project) + "/foreshadowing";
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [search, setSearch] = useState("");
  const [listing, setListing] = useState<Listing>();
  const [detail, setDetail] = useState<Detail>();
  const [draft, setDraft] = useState<RecordInput>();
  const [source, setSource] = useState<Source>();
  const [chapterId, setChapterId] = useState("");
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(0);
  useEffect(() => {
    onBusy(busy || editing);
    return () => onBusy(false);
  }, [busy, editing, onBusy]);
  useEffect(() => {
    let live = true;
    void api<Listing>(base)
      .then((r) => {
        if (live) setListing(r);
      })
      .catch((e) => {
        if (live) setError(String(e));
      });
    return () => {
      live = false;
    };
  }, [base, state.readiness.manuscript_revision]);
  async function act(task: () => Promise<void>) {
    if (busy) return;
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
  function change(value: Partial<RecordInput>) {
    setEditing(true);
    setDraft(
      (d) => d && { ...d, ...value, request_id: uid(), confirmed: false },
    );
  }
  async function refresh(offset = 0) {
    setListing(
      await api<Listing>(
        `${base}?search=${encodeURIComponent(search)}&offset=${offset}`,
      ),
    );
  }
  async function open(key: string) {
    const r = await api<Detail>(`${base}/${key}`);
    setDetail(r);
    setDraft({
      ...r.current.request,
      request_id: uid(),
      parent_id: r.current.version_id,
      base_revision: r.base_revision,
      confirmed: false,
    });
    setSource(undefined);
    setChapterId("");
    setEditing(false);
  }
  const quote = source
    ? Array.from(source.content).slice(start, end).join("")
    : "";
  function add(role: "setups" | "payoffs") {
    if (
      !source ||
      !draft ||
      start < 0 ||
      end <= start ||
      end > Array.from(source.content).length ||
      !quote.trim() ||
      quote.length > 4000
    )
      return;
    const anchor = {
      chapter_id: source.chapter_id,
      version_id: source.version_id,
      text_hash: source.text_hash,
      start,
      end,
      exact_quote: quote,
    };
    change({
      [role]: [...draft[role], anchor],
      ...(role === "setups" && draft.status === "planned"
        ? { status: "open" }
        : {}),
    });
  }
  return (
    <details className="studio-subpanel">
      <summary>伏笔设置与回收</summary>
      <p>
        计划与正文分别记录。回收状态由作者核对；引用失效后需重新复核，不会自动改写正文。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy || editing}>
        <legend>查找伏笔</legend>
        <label>
          伏笔名称检索
          <input
            value={search}
            maxLength={200}
            onChange={(e) => setSearch(e.target.value)}
          />
        </label>
        <button onClick={() => void act(() => refresh())}>检索伏笔</button>
        <button
          onClick={() =>
            void act(async () => {
              const r = await api<Listing>(base);
              setListing(r);
              setDraft(fresh(r.base_revision));
              setEditing(true);
              setDetail(undefined);
              setSource(undefined);
              setChapterId("");
            })
          }
        >
          新建伏笔
        </button>
        <p>共 {listing?.total ?? 0} 条，每页最多 50 条。</p>
        <ul>
          {listing?.items.map((item) => (
            <li key={item.tracking_id}>
              <button onClick={() => void act(() => open(item.tracking_id))}>
                {item.title}
              </button>{" "}
              · {labels[item.status]} · 设置 {item.setup_count} / 回收{" "}
              {item.payoff_count}
              {item.first_chapter != null &&
                ` · 预计第 ${item.first_chapter}–${item.last_chapter} 章`}
              {item.needs_review && " · 引用已变化，需复核"}
              {item.outside_window && " · 回收位置在预期区间外"}
            </li>
          ))}
        </ul>
        <button
          disabled={!listing || listing.offset === 0}
          onClick={() =>
            void act(() => refresh(Math.max(0, (listing?.offset ?? 0) - 50)))
          }
        >
          上一页伏笔
        </button>
        <button
          disabled={!listing || listing.offset + 50 >= listing.total}
          onClick={() => void act(() => refresh((listing?.offset ?? 0) + 50))}
        >
          下一页伏笔
        </button>
      </fieldset>
      {draft && (
        <fieldset disabled={busy}>
          <legend>登记伏笔版本</legend>
          <div className="studio-form-grid">
            <label>
              伏笔标题
              <input
                maxLength={200}
                value={draft.title}
                onChange={(e) => change({ title: e.target.value })}
              />
            </label>
            <label>
              伏笔状态
              <select
                value={draft.status}
                onChange={(e) => change({ status: e.target.value })}
              >
                {Object.entries(labels).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              预计回收起始章
              <input
                type="number"
                min={1}
                max={100000}
                value={draft.first_chapter ?? ""}
                onChange={(e) =>
                  change({
                    first_chapter: e.target.value
                      ? Number(e.target.value)
                      : null,
                  })
                }
              />
            </label>
            <label>
              预计回收结束章
              <input
                type="number"
                min={1}
                max={100000}
                value={draft.last_chapter ?? ""}
                onChange={(e) =>
                  change({
                    last_chapter: e.target.value
                      ? Number(e.target.value)
                      : null,
                  })
                }
              />
            </label>
            <label>
              伏笔复核人
              <input
                maxLength={200}
                value={draft.reviewer}
                onChange={(e) => change({ reviewer: e.target.value })}
              />
            </label>
          </div>
          <label>
            伏笔登记说明
            <textarea
              value={draft.note}
              maxLength={4000}
              onChange={(e) => change({ note: e.target.value })}
            />
          </label>
          <label>
            伏笔来源章节
            <select
              value={chapterId}
              onChange={(e) => {
                const id = e.target.value;
                setChapterId(id);
                setSource(undefined);
                change({});
                setStart(0);
                setEnd(0);
                if (id)
                  void act(async () => {
                    const r = await api<ChapterState>(
                      `${studioBase(state.project)}/chapters/${id}`,
                    );
                    const version = r.versions.find(
                      (v) => v.id === r.acceptance.current_version,
                    );
                    if (!version)
                      throw new Error("该章节还没有正式稿，请先接受正文。");
                    const text = await api<{ content: string }>(
                      `${studioBase(state.project)}/chapters/${id}/versions/${version.id}`,
                    );
                    if (Array.from(text.content).length > 200000)
                      throw new Error("单章超过伏笔审查上限，请先拆分章节。");
                    setSource({
                      ...text,
                      chapter_id: id,
                      version_id: version.id,
                      text_hash: version.content_hash,
                    });
                    change({ base_revision: r.acceptance.base_revision });
                  });
              }}
            >
              <option value="">选择当前正式稿</option>
              {state.chapters.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.position} · {c.title}
                </option>
              ))}
            </select>
          </label>
          {source && (
            <>
              <label>
                伏笔来源原文（可选取）
                <textarea
                  readOnly
                  value={source.content.replace(/\r\n?/g, "\n")}
                  onSelect={(e) => {
                    const t = e.currentTarget;
                    const a = originalOffset(source.content, t.selectionStart),
                      b = originalOffset(source.content, t.selectionEnd);
                    if (a !== null && b !== null && b > a) {
                      setStart(a);
                      setEnd(b);
                    }
                  }}
                />
              </label>
              <div className="studio-form-grid">
                <label>
                  伏笔引用起点
                  <input
                    type="number"
                    min={0}
                    value={start}
                    onChange={(e) => setStart(Number(e.target.value))}
                  />
                </label>
                <label>
                  伏笔引用终点
                  <input
                    type="number"
                    min={0}
                    value={end}
                    onChange={(e) => setEnd(Number(e.target.value))}
                  />
                </label>
              </div>
              <p>按原文字符计数，起点含、终点不含。选中：</p>
              <blockquote style={{ whiteSpace: "pre-wrap" }}>
                {quote}
              </blockquote>
              <button
                disabled={
                  !quote.trim() ||
                  quote.length > 4000 ||
                  draft.setups.length >= 32
                }
                onClick={() => add("setups")}
              >
                加入设置证据
              </button>
              <button
                disabled={
                  !quote.trim() ||
                  quote.length > 4000 ||
                  draft.payoffs.length >= 32
                }
                onClick={() => add("payoffs")}
              >
                加入回收证据
              </button>
            </>
          )}
          {(["setups", "payoffs"] as const).map((role) => (
            <div key={role}>
              <h4>{role === "setups" ? "设置证据" : "回收证据"}</h4>
              {draft[role].map((anchor, index) => (
                <details key={index}>
                  <summary>
                    {state.chapters.find((c) => c.id === anchor.chapter_id)
                      ?.title ?? anchor.chapter_id}{" "}
                    · {anchor.start}–{anchor.end}
                  </summary>
                  <p>原文版本 {anchor.version_id}</p>
                  <blockquote style={{ whiteSpace: "pre-wrap" }}>
                    {anchor.exact_quote}
                  </blockquote>
                  <button
                    onClick={() =>
                      change({
                        [role]: draft[role].filter((_, i) => i !== index),
                      })
                    }
                  >
                    移除此条{role === "setups" ? "设置" : "回收"}证据
                  </button>
                </details>
              ))}
            </div>
          ))}
          <label>
            <input
              type="checkbox"
              checked={draft.confirmed}
              onChange={(e) =>
                setDraft({ ...draft, confirmed: e.target.checked })
              }
            />
            我已核对伏笔状态及引用原文
          </label>
          <button
            disabled={
              !draft.confirmed ||
              !draft.title.trim() ||
              !draft.note.trim() ||
              !draft.reviewer.trim()
            }
            onClick={() =>
              void act(async () => {
                await api(base, "POST", draft);
                await refresh();
                await open(draft.tracking_id);
                setNotice("伏笔新版本已保存，正文未改变。");
              })
            }
          >
            保存伏笔版本
          </button>
          <button
            onClick={() => {
              setDraft(undefined);
              setSource(undefined);
              setDetail(undefined);
              setEditing(false);
              setNotice("已放弃本次未保存修改，已保存记录仍保留。");
            }}
          >
            放弃本次伏笔编辑
          </button>
          {editing && <p>有未保存的伏笔编辑。保存或放弃后可切换作品与页面。</p>}
        </fieldset>
      )}
      {detail && (
        <section aria-label="伏笔历史版本">
          <h3>伏笔历史版本</h3>
          <p>
            共 {detail.total} 个版本；引用有效性核对至正文修订{" "}
            {detail.base_revision}，重新打开可刷新。
          </p>
          {detail.history.map((item) => (
            <details key={item.version_id}>
              <summary>
                {item.title} · {labels[item.status]} · {item.created_at}
                {item.needs_review ? " · 引用需复核" : ""}
              </summary>
              <p>
                {item.request.reviewer}：{item.request.note}
              </p>
              {item.outside_window && (
                <p>回收位置在预期区间外，请核对叙事安排。</p>
              )}
              {item.evidence.map((e, i) => (
                <div key={i}>
                  <p>
                    {e.role === "setups" ? "设置" : "回收"} ·{" "}
                    {e.chapter_title ?? "来源不可读"} ·{" "}
                    {e.current ? "当前正式稿" : "历史或失效引用"}
                  </p>
                  <p>
                    原文版本 {e.source.version_id} · {e.source.start}–
                    {e.source.end}
                  </p>
                  <blockquote style={{ whiteSpace: "pre-wrap" }}>
                    {e.source.exact_quote}
                  </blockquote>
                  {e.error && <p>{e.error}</p>}
                </div>
              ))}
            </details>
          ))}
          <button
            disabled={busy || detail.offset === 0}
            onClick={() =>
              void act(async () =>
                setDetail(
                  await api(
                    `${base}/${detail.current.tracking_id}?offset=${Math.max(0, detail.offset - 20)}`,
                  ),
                ),
              )
            }
          >
            上一页伏笔历史
          </button>
          <button
            disabled={busy || detail.offset + 20 >= detail.total}
            onClick={() =>
              void act(async () =>
                setDetail(
                  await api(
                    `${base}/${detail.current.tracking_id}?offset=${detail.offset + 20}`,
                  ),
                ),
              )
            }
          >
            下一页伏笔历史
          </button>
        </section>
      )}
    </details>
  );
}
