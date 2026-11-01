import PlainError from "./PlainError";
import { useEffect, useState } from "react";
import { api } from "./api";

type Options = {
  query: { question: string; perspective: string };
  projects: { id: string; title: string }[];
  entities: { id: string; name: string; entity_type: string }[];
  story_axes: string[];
  readiness?: { memory_ready: boolean };
};
export type QueryPrepared = {
  scope_hash: string;
  scope: {
    estimated_input: number;
    retrieved: unknown[];
    task: { query: { question: string } };
  };
  request: Record<string, unknown>;
};
export default function LongformQuerySelector({
  url,
  queries,
  disabled,
  onPrepare,
  onChange,
  onBusy,
}: {
  url: string;
  queries: { id: string; question: string }[];
  disabled: boolean;
  onPrepare: (value: QueryPrepared) => void;
  onChange: () => void;
  onBusy: (value: boolean) => void;
}) {
  const [query, setQuery] = useState("");
  const [project, setProject] = useState("");
  const [options, setOptions] = useState<Options>();
  const [policy, setPolicy] = useState("author_audit");
  const [entities, setEntities] = useState<string[]>([]);
  const [character, setCharacter] = useState("");
  const [axis, setAxis] = useState("");
  const [storyAt, setStoryAt] = useState(1);
  const [scene, setScene] = useState(1);
  const [input, setInput] = useState(24000);
  const [output, setOutput] = useState(6000);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    let closed = false;
    setOptions(undefined);
    setEntities([]);
    setCharacter("");
    setAxis("");
    setError("");
    if (query) {
      setLoading(true);
      void api<Options>(
        `${url}/options/${query}${project ? `?memory_project_id=${encodeURIComponent(project)}` : ""}`,
      )
        .then((value) => {
          if (!closed) {
            setOptions(value);
            setAxis(value.story_axes[0] ?? "");
          }
        })
        .catch((e) => {
          if (!closed) setError(String(e));
        })
        .finally(() => {
          if (!closed) setLoading(false);
        });
    } else setLoading(false);
    return () => {
      closed = true;
    };
  }, [url, query, project]);
  function changed() {
    onChange();
    setError("");
  }
  async function prepare() {
    onBusy(true);
    setError("");
    try {
      const value = await api<QueryPrepared>(`${url}/selection`, "POST", {
        query_id: query,
        memory_project_id: project,
        policy,
        entity_ids: policy === "author_audit" ? entities : [],
        character_id: policy === "character" ? character : null,
        story_axis: axis,
        story_at: storyAt,
        narrative_scene: scene,
        budget: {
          window_tokens: input + output + 2000,
          input_tokens: input,
          output_tokens: output,
          overhead_tokens: 1000,
          safety_tokens: 1000,
        },
      });
      onPrepare(value);
    } catch (e) {
      setError(String(e));
    } finally {
      onBusy(false);
    }
  }
  return (
    <fieldset disabled={disabled || loading}>
      <legend>选择要查询的记忆</legend>
      <label>
        准备哪个固定问题
        <select
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setProject("");
            changed();
          }}
        >
          <option value="">选择问题</option>
          {queries.map((q) => (
            <option key={q.id} value={q.id}>
              {q.question}
            </option>
          ))}
        </select>
      </label>
      {loading && <p role="status">正在核对原稿与可用记忆作品。</p>}
      {error && <PlainError error={error} />}
      {options && (
        <>
          <p>
            计划中的视角：{options.query.perspective}
            。请核对下面选择是否对应这个视角。
          </p>
          <label>
            使用哪部作品的记忆
            <select
              value={project}
              onChange={(e) => {
                setProject(e.target.value);
                changed();
              }}
            >
              <option value="">选择原文完全一致的作品</option>
              {options.projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title}
                </option>
              ))}
            </select>
          </label>
          {!options.projects.length && (
            <p>
              还没有原文完全对应的作品。先建立测试副本，再在故事记忆页完成记忆提取、审查与重建。
            </p>
          )}
          {project && (
            <>
              <p>
                {options.readiness?.memory_ready
                  ? "所选记忆已就绪。"
                  : "所选记忆尚未就绪；请先在故事记忆页完成重建审查。"}
              </p>
              <label>
                查询视角
                <select
                  value={policy}
                  onChange={(e) => {
                    setPolicy(e.target.value);
                    setEntities([]);
                    setCharacter("");
                    changed();
                  }}
                >
                  <option value="author_audit">作者核对</option>
                  <option value="character">人物所知</option>
                </select>
              </label>
              {policy === "character" ? (
                <label>
                  查询人物
                  <select
                    value={character}
                    onChange={(e) => {
                      setCharacter(e.target.value);
                      changed();
                    }}
                  >
                    <option value="">选择人物</option>
                    {options.entities
                      .filter((e) => e.entity_type === "character")
                      .map((e) => (
                        <option key={e.id} value={e.id}>
                          {e.name}
                        </option>
                      ))}
                  </select>
                </label>
              ) : (
                <div role="group" aria-label="查询涉及的人物或事物">
                  {options.entities.map((e) => (
                    <label key={e.id}>
                      <input
                        type="checkbox"
                        checked={entities.includes(e.id)}
                        onChange={(event) => {
                          setEntities((value) =>
                            event.target.checked
                              ? [...value, e.id]
                              : value.filter((id) => id !== e.id),
                          );
                          changed();
                        }}
                      />
                      {e.name}
                    </label>
                  ))}
                </div>
              )}
              <label>
                查询时间轴
                <select
                  value={axis}
                  onChange={(e) => {
                    setAxis(e.target.value);
                    changed();
                  }}
                >
                  <option value="">选择已建立的时间轴</option>
                  {options.story_axes.map((a) => (
                    <option key={a} value={a}>
                      {a}
                    </option>
                  ))}
                </select>
              </label>
              <p>
                时间点和场景序号使用故事记忆中的编号。不要把读者已知内容当成人物已知内容。
              </p>
              <label>
                故事时间点
                <input
                  type="number"
                  min={0}
                  value={storyAt}
                  onChange={(e) => {
                    setStoryAt(Number(e.target.value));
                    changed();
                  }}
                />
              </label>
              <label>
                本章场景序号
                <input
                  type="number"
                  min={1}
                  value={scene}
                  onChange={(e) => {
                    setScene(Number(e.target.value));
                    changed();
                  }}
                />
              </label>
              <label>
                查询输入预算
                <input
                  type="number"
                  min={1}
                  max={2000000}
                  value={input}
                  onChange={(e) => {
                    setInput(Number(e.target.value));
                    changed();
                  }}
                />
              </label>
              <label>
                查询输出预算
                <input
                  type="number"
                  min={1}
                  max={8192}
                  value={output}
                  onChange={(e) => {
                    setOutput(Number(e.target.value));
                    changed();
                  }}
                />
              </label>
              <button
                disabled={
                  !axis ||
                  !options.readiness?.memory_ready ||
                  (policy === "character"
                    ? !character
                    : entities.length === 0 || entities.length > 64)
                }
                onClick={() => void prepare()}
              >
                按选择准备查询
              </button>
            </>
          )}
        </>
      )}
    </fieldset>
  );
}
