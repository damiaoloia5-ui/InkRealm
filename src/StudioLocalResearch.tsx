import { useEffect, useState } from "react";
import { api } from "./api";
import PlainError from "./PlainError";
import type { ResearchSelection } from "./StudioResearchCases";
import "./localResearch.css";

type Source = {
  id: string;
  title: string;
  analysis_allowed: boolean;
  withdrawn: boolean;
  evaluation_reserved?: boolean;
};
type Match = ResearchSelection & {
  book_title: string;
  chapter_title: string;
  text: string;
  remote_processing_allowed: boolean;
};
type Results = {
  items: Match[];
  returned_characters: number;
  limited: boolean;
  skipped_sources: number;
};
type Summary = {
  snapshot_id: string;
  title: string;
  reused: boolean;
  chapters: number;
  characters: number;
  paragraphs: number;
  repeated_paragraphs: number;
};

export default function StudioLocalResearch({
  base,
  source,
  disabled,
  onBusy,
  onSelect,
}: {
  base: string;
  source?: Source;
  disabled: boolean;
  onBusy: (value: boolean) => void;
  onSelect: (selection: ResearchSelection) => Promise<void>;
}) {
  const [query, setQuery] = useState("");
  const [indexed, setIndexed] = useState(0);
  const [summary, setSummary] = useState<Summary>();
  const [results, setResults] = useState<Results>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    let stopped = false;
    void api<{ indexed_snapshots: number }>(`${base}/local`)
      .then((v) => {
        if (!stopped) setIndexed(v.indexed_snapshots);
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
  const canOrganize =
    source &&
    source.analysis_allowed &&
    !source.withdrawn &&
    !source.evaluation_reserved;
  return (
    <section className="studio-card local-research" aria-label="本地资料检索">
      <h3>先从资料里找</h3>
      <p>整理一次，反复查找。不调用 AI，不消耗模型额度。</p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={disabled || busy}>
        <legend>本地整理</legend>
        <p>
          {source
            ? `当前资料：${source.title}`
            : "先在下方打开一份已保存资料，再整理供检索。"}
        </p>
        <button
          disabled={!canOrganize}
          onClick={() =>
            void act(async () => {
              if (!source) return;
              const value = await api<Summary>(
                `${base}/snapshots/${source.id}/organize`,
                "POST",
              );
              setSummary(value);
              setResults(undefined);
              setIndexed(
                (await api<{ indexed_snapshots: number }>(`${base}/local`))
                  .indexed_snapshots,
              );
              setNotice(
                value.reused
                  ? "资料已整理过，直接复用，无需重复分析。"
                  : "整理完成，可以在本机查找原文了。",
              );
            })
          }
        >
          整理这份资料
        </button>
        {source && !canOrganize && (
          <p>仅可整理允许本地研究、尚未撤回且未留作独立测试的资料。</p>
        )}
        {summary && summary.snapshot_id === source?.id && (
          <p>
            已取得 {summary.chapters} 章，共{" "}
            {summary.characters.toLocaleString()} 字符、
            {summary.paragraphs.toLocaleString()} 个非空段落。
            {summary.repeated_paragraphs > 0 &&
              ` 其中有 ${summary.repeated_paragraphs} 处章内完全重复的长段落，可回读核对。`}
            这是文字统计，不代表已理解剧情或取得全书。
          </p>
        )}
      </fieldset>
      <fieldset disabled={disabled || busy}>
        <legend>找相关原文</legend>
        <label>
          查找关键词
          <input
            value={query}
            maxLength={80}
            placeholder="如：退婚、灵石，或分别输入关键词"
            onChange={(e) => {
              setQuery(e.target.value);
              setResults(undefined);
            }}
          />
        </label>
        <button
          disabled={!query.trim() || indexed === 0}
          onClick={() =>
            void act(async () => {
              setResults(undefined);
              setResults(
                await api<Results>(`${base}/local/search`, "POST", {
                  query: query.trim(),
                }),
              );
            })
          }
        >
          在本地查找
        </button>
        <small>
          本作品已整理 {indexed}{" "}
          份资料。多个关键词需同时命中；资料更新后需重新整理。
        </small>
      </fieldset>
      {results && (
        <div aria-live="polite">
          <p>
            {results.items.length
              ? `找到 ${results.items.length} 段，共 ${results.returned_characters.toLocaleString()} 字符。`
              : "没有找到可用选段。试试更短的关键词，或整理更多资料。"}
            {results.limited && " 仅显示本次上限内的结果，请缩小关键词范围。"}
            {results.skipped_sources > 0 && " 已跳过更新或不再允许研究的资料。"}
          </p>
          {results.items.map((item) => (
            <article
              className="studio-card"
              key={`${item.snapshot_id}:${item.chapter_id}:${item.start}`}
            >
              <h4>
                {item.book_title} · {item.chapter_title}
              </h4>
              <p className="local-research-preview">
                {Array.from(item.text).slice(0, 160).join("")}
                {Array.from(item.text).length > 160 && "…"}
              </p>
              <details>
                <summary>展开完整选段</summary>
                <blockquote>{item.text}</blockquote>
              </details>
              <button
                disabled={disabled || busy}
                onClick={() =>
                  void act(async () => {
                    await onSelect({
                      snapshot_id: item.snapshot_id,
                      chapter_id: item.chapter_id,
                      start: item.start,
                      end: item.end,
                    });
                    setNotice(
                      item.remote_processing_allowed
                        ? "已选中这段原文。展开下方“研究选段与案例库”可继续；尚未调用模型。"
                        : "已打开这段原文；当前资料仅允许本地研究，不会发送给模型。",
                    );
                  })
                }
              >
                查看并选用这段
              </button>
              {!item.remote_processing_allowed && <small>仅在本地查看</small>}
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
