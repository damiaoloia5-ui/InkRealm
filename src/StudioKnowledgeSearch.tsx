import { useState } from "react";
import { api } from "./api";
import PlainError from "./PlainError";

type Match = {
  release_id: string;
  case_id: string;
  mechanism: string;
  applicable_context: string[];
  genre_scope: string[];
  counterexample: string;
};
type Result = {
  items: Match[];
  next_offset: number | null;
  skipped_inactive: number;
};
const topics = {
  technique: "叙事写法",
  dialogue: "对话设计",
  prose: "语句推进",
  character: "人物与情绪",
  plot: "剧情设计",
  world: "世界设定",
  map: "地图设计",
  dungeon: "副本设计",
  other: "其他写法",
};

export default function StudioKnowledgeSearch({
  base,
  onChoose,
}: {
  base: string;
  onChoose: (item: Match) => void;
}) {
  const [query, setQuery] = useState("");
  const [topic, setTopic] = useState("all");
  const [result, setResult] = useState<Result>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [searched, setSearched] = useState("");
  const key = JSON.stringify({ query, topic });
  async function search(offset = 0) {
    setBusy(true);
    setError("");
    setResult(undefined);
    try {
      const value = await api<Result>(`${base}/knowledge/search`, "POST", {
        query,
        topic,
        offset,
      });
      setResult(value);
      setSearched(key);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section aria-label="查找已学写法">
      <p>先找已核对的写法。本地查找不调用模型。</p>
      {error && <PlainError error={error} />}
      <fieldset disabled={busy}>
        <legend>找适合当前场景的写法</legend>
        <label>
          写法关键词
          <input
            value={query}
            maxLength={80}
            placeholder="例如：对话 冲突；留空可浏览"
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
        <label>
          写法类别
          <select
            aria-label="写法类别"
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
          >
            <option value="all">全部写法</option>
            {Object.entries(topics).map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <button onClick={() => void search()}>查找已学写法</button>
        {busy && <p role="status">正在本地查找…</p>}
        {result && searched === key && (
          <>
            <p role="status">
              本地找到 {result.items.length} 条可用写法，本次查找未调用模型。
            </p>
            {result.items.map((item) => (
              <article
                className="studio-card"
                key={item.release_id + item.case_id}
              >
                <p>{item.mechanism}</p>
                <p>
                  适用：{item.genre_scope.join("；")} ·{" "}
                  {item.applicable_context.join("；")}
                </p>
                <p>反例：{item.counterexample}</p>
                <button onClick={() => onChoose(item)}>选用这条写法</button>
              </article>
            ))}
            {!result.items.length && (
              <p>
                这一批没有匹配的可用写法。可换关键词、查看下一批，或到“导入与拆书”核对并收录知识。
              </p>
            )}
            {result.skipped_inactive > 0 && <p>已跳过来源失效的记录。</p>}
            {result.next_offset !== null && (
              <button onClick={() => void search(result.next_offset!)}>
                下一批写法
              </button>
            )}
          </>
        )}
      </fieldset>
    </section>
  );
}
