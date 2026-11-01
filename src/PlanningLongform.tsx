import PlainError from "./PlainError";
import { useState } from "react";
import { api } from "./api";
import { nodeId, type LongformOutline, type PlanContent } from "./planning";

type Props = {
  content: PlanContent;
  locked: boolean;
  edit: (change: (draft: PlanContent) => void) => void;
};
const selected = (event: React.ChangeEvent<HTMLSelectElement>) =>
  Array.from(event.target.selectedOptions, (o) => o.value);

export default function PlanningLongform({ content, locked, edit }: Props) {
  function change(fn: (draft: LongformOutline) => void) {
    edit((p) => {
      p.longform ??= { volumes: [], subplots: [] };
      fn(p.longform);
    });
  }
  return (
    <section className="planning-sheet" aria-label="多卷与支线规划">
      <h2>多卷与支线</h2>
      <p>
        卷可以只留远期总纲，随后补充细纲。触发条件是写作计划，尚不是已经发生的事实。
      </p>
      <fieldset disabled={locked}>
        {content.longform?.volumes.map((v, i) => (
          <details key={v.id} open>
            <summary>
              卷 {i + 1} · {v.title || "未命名"}
            </summary>
            <label>
              卷名
              <input
                value={v.title}
                onChange={(e) =>
                  change((p) => {
                    p.volumes[i].title = e.target.value;
                  })
                }
              />
            </label>
            <label>
              卷总纲
              <textarea
                value={v.narrative}
                onChange={(e) =>
                  change((p) => {
                    p.volumes[i].narrative = e.target.value;
                  })
                }
              />
            </label>
            <label>
              起始章位
              <input
                type="number"
                min={1}
                max={100000}
                value={v.first_position}
                onChange={(e) =>
                  change((p) => {
                    p.volumes[i].first_position = Number(e.target.value);
                  })
                }
              />
            </label>
            <label>
              结束章位
              <input
                type="number"
                min={1}
                max={100000}
                value={v.last_position}
                onChange={(e) =>
                  change((p) => {
                    p.volumes[i].last_position = Number(e.target.value);
                  })
                }
              />
            </label>
            <label>
              卷内事件弧（可多选）
              <select
                multiple
                value={v.arc_ids}
                onChange={(e) =>
                  change((p) => {
                    p.volumes[i].arc_ids = selected(e);
                  })
                }
              >
                {content.arcs.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.title || "未命名事件弧"}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              onClick={() =>
                change((p) => {
                  p.volumes.splice(i, 1);
                })
              }
            >
              移除卷划分
            </button>
          </details>
        ))}
        <button
          type="button"
          disabled={(content.longform?.volumes.length ?? 0) >= 64}
          onClick={() =>
            change((p) => {
              const first = (p.volumes.at(-1)?.last_position ?? 0) + 1;
              p.volumes.push({
                id: nodeId("volume"),
                title: "",
                narrative: "",
                first_position: first,
                last_position: Math.max(
                  first,
                  content.chapters.at(-1)?.position ?? first,
                ),
                arc_ids: content.arcs
                  .filter(
                    (a) => !p.volumes.some((v) => v.arc_ids.includes(a.id)),
                  )
                  .map((a) => a.id),
              });
            })
          }
        >
          添加卷总纲
        </button>
        {content.longform?.subplots.map((s, i) => (
          <details key={s.id} open>
            <summary>
              支线 {i + 1} · {s.title || "未命名"}
            </summary>
            <label>
              支线名称
              <input
                value={s.title}
                onChange={(e) =>
                  change((p) => {
                    p.subplots[i].title = e.target.value;
                  })
                }
              />
            </label>
            <label>
              支线走向
              <textarea
                value={s.throughline}
                onChange={(e) =>
                  change((p) => {
                    p.subplots[i].throughline = e.target.value;
                  })
                }
              />
            </label>
            {s.triggers.map((t, j) => (
              <fieldset key={j}>
                <legend>触发 {j + 1}</legend>
                <label>
                  触发章纲
                  <select
                    value={t.chapter_id}
                    onChange={(e) =>
                      change((p) => {
                        p.subplots[i].triggers[j].chapter_id = e.target.value;
                        p.subplots[i].triggers[j].setup_chapter_ids = [];
                      })
                    }
                  >
                    {content.chapters.map((c) => (
                      <option key={c.id} value={c.id}>
                        第 {c.position} 章 · {c.title}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  触发条件
                  <textarea
                    value={t.condition}
                    onChange={(e) =>
                      change((p) => {
                        p.subplots[i].triggers[j].condition = e.target.value;
                      })
                    }
                  />
                </label>
                <label>
                  预期后果
                  <textarea
                    value={t.consequence}
                    onChange={(e) =>
                      change((p) => {
                        p.subplots[i].triggers[j].consequence = e.target.value;
                      })
                    }
                  />
                </label>
                <label>
                  依赖的铺垫章纲（可多选）
                  <select
                    multiple
                    value={t.setup_chapter_ids}
                    onChange={(e) =>
                      change((p) => {
                        p.subplots[i].triggers[j].setup_chapter_ids =
                          selected(e);
                      })
                    }
                  >
                    {content.chapters
                      .filter(
                        (c) =>
                          c.position <
                          (content.chapters.find((c) => c.id === t.chapter_id)
                            ?.position ?? 0),
                      )
                      .map((c) => (
                        <option key={c.id} value={c.id}>
                          第 {c.position} 章 · {c.title}
                        </option>
                      ))}
                  </select>
                </label>
                <button
                  type="button"
                  disabled={s.triggers.length === 1}
                  onClick={() =>
                    change((p) => {
                      p.subplots[i].triggers.splice(j, 1);
                    })
                  }
                >
                  移除触发
                </button>
              </fieldset>
            ))}
            <button
              type="button"
              disabled={
                s.triggers.length >= 256 ||
                s.triggers.length >= content.chapters.length
              }
              onClick={() =>
                change((p) => {
                  const chapter = content.chapters.find(
                    (c) => !s.triggers.some((t) => t.chapter_id === c.id),
                  );
                  if (chapter)
                    p.subplots[i].triggers.push({
                      chapter_id: chapter.id,
                      condition: "",
                      consequence: "",
                      setup_chapter_ids: [],
                    });
                })
              }
            >
              添加触发
            </button>
            <button
              type="button"
              onClick={() =>
                change((p) => {
                  p.subplots.splice(i, 1);
                })
              }
            >
              移除支线
            </button>
          </details>
        ))}
        <button
          type="button"
          disabled={
            !content.chapters.length ||
            (content.longform?.subplots.length ?? 0) >= 128
          }
          onClick={() =>
            change((p) => {
              p.subplots.push({
                id: nodeId("subplot"),
                title: "",
                throughline: "",
                triggers: [
                  {
                    chapter_id: content.chapters[0].id,
                    condition: "",
                    consequence: "",
                    setup_chapter_ids: [],
                  },
                ],
              });
            })
          }
        >
          添加支线
        </button>
      </fieldset>
    </section>
  );
}

type ImpactNode = {
  id: string;
  title: string;
  position: number | null;
  removed: boolean;
};
type Impact = {
  direct: ImpactNode[];
  dependent: ImpactNode[];
  unaffected_count: number;
  note: string;
};
export function PlanningImpact({
  base,
  version,
  baseline,
  disabled,
}: {
  base: string;
  version?: string;
  baseline?: string | null;
  disabled: boolean;
}) {
  const [result, setResult] = useState<{ key: string; value: Impact }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const key = JSON.stringify([base, version, baseline]);
  return (
    <section aria-label="规划影响预览" className="planning-sheet">
      <h2>与当前选用规划比较</h2>
      <p>保存候选后，查看直接改动和沿已登记依赖传递的影响。</p>
      <button
        disabled={
          disabled || busy || !version || !baseline || version === baseline
        }
        onClick={() => {
          setBusy(true);
          setError("");
          void api<Impact>(
            `${base}/plans/${version}/impact?baseline_id=${baseline}`,
          )
            .then((value) => setResult({ key, value }))
            .catch((e) => setError(String(e)))
            .finally(() => setBusy(false));
        }}
      >
        检查规划影响
      </button>
      {error && <PlainError error={error} />}
      {!disabled && result?.key === key && (
        <>
          <p>{result.value.note}</p>
          <p>未发现依赖影响的节点：{result.value.unaffected_count}</p>
          {(["direct", "dependent"] as const).map((kind) => (
            <details key={kind} open>
              <summary>
                {kind === "direct" ? "直接改动" : "依赖影响"} ·{" "}
                {result.value[kind].length}
              </summary>
              <ul>
                {result.value[kind].map((n) => (
                  <li key={n.id}>
                    {n.position ? `第 ${n.position} 章 · ` : ""}
                    {n.title}
                    {n.removed ? "（已移除）" : ""}
                  </li>
                ))}
              </ul>
            </details>
          ))}
        </>
      )}
    </section>
  );
}
