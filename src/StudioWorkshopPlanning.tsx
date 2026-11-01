import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";
type Plan = {
  selected: {
    content: {
      chapters: { id: string; title: string; position: number }[];
      story_units?: {
        unit: { id: string; title: string };
        chapter_ids: string[];
      }[];
    };
  } | null;
};
type Preview = {
  preview_hash: string;
  boundary: string;
  affected_chapters: { id: string; title: string; position: number }[];
  accepted_at_positions: { title: string; position: number }[];
};
export default function StudioWorkshopPlanning({
  base,
  disabled,
  onBusy,
  onChanged,
}: {
  base: string;
  disabled: boolean;
  onBusy: (v: boolean) => void;
  onChanged: () => Promise<void>;
}) {
  const [plan, setPlan] = useState<Plan>(),
    [unit, setUnit] = useState(""),
    [operation, setOperation] = useState("remap"),
    [chapters, setChapters] = useState<string[]>([]);
  const [busy, setBusy] = useState(false),
    [preview, setPreview] = useState<Preview>(),
    [confirmed, setConfirmed] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useState("");
  const pending = useRef(uid()),
    locked = disabled || busy;
  useEffect(() => {
    onBusy(busy);
    return () => onBusy(false);
  }, [busy, onBusy]);
  async function act(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  function invalidate() {
    setPreview(undefined);
    setConfirmed(false);
    pending.current = uid();
  }
  const current = plan?.selected?.content.story_units?.find(
    (u) => u.unit.id === unit,
  );
  return (
    <section>
      <h3>已采用单元的章纲关联</h3>
      <p>
        可跨章关联、改接其他章纲，或撤回选中的未写部分。这里只调整计划，既有章纲文字和正文均保留。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <button
        disabled={locked}
        onClick={() =>
          void act(async () => {
            setPlan(await api(base + "/workshop/planning-state"));
            setUnit("");
            setChapters([]);
            invalidate();
          })
        }
      >
        读取当前采用规划
      </button>
      {plan && !plan.selected && <p>尚无选用规划。</p>}
      {plan?.selected && (
        <>
          <label>
            剧情单元
            <select
              value={unit}
              disabled={locked}
              onChange={(e) => {
                setUnit(e.target.value);
                setChapters(
                  plan.selected?.content.story_units?.find(
                    (u) => u.unit.id === e.target.value,
                  )?.chapter_ids ?? [],
                );
                invalidate();
              }}
            >
              <option value="">选择单元</option>
              {plan.selected.content.story_units?.map((u) => (
                <option key={u.unit.id} value={u.unit.id}>
                  {u.unit.title}
                </option>
              ))}
            </select>
          </label>
          <label>
            操作
            <select
              value={operation}
              disabled={locked}
              onChange={(e) => {
                setOperation(e.target.value);
                setChapters(current?.chapter_ids ?? []);
                invalidate();
              }}
            >
              <option value="remap">重新关联到选中章纲</option>
              <option value="withdraw">撤回选中的章纲关联</option>
            </select>
          </label>
          {unit &&
            plan.selected.content.chapters
              .filter(
                (c) =>
                  operation === "remap" || current?.chapter_ids.includes(c.id),
              )
              .map((c) => (
                <label key={c.id}>
                  <input
                    type="checkbox"
                    checked={chapters.includes(c.id)}
                    disabled={locked}
                    onChange={(e) => {
                      setChapters(
                        e.target.checked
                          ? [...chapters, c.id]
                          : chapters.filter((id) => id !== c.id),
                      );
                      invalidate();
                    }}
                  />
                  第 {c.position} 章 · {c.title}
                </label>
              ))}
          <button
            disabled={locked || !unit || !chapters.length}
            onClick={() =>
              void act(async () => {
                setPreview(
                  await api(base + "/workshop/mapping-preview", "POST", {
                    operation,
                    unit_id: unit,
                    chapter_ids: chapters,
                  }),
                );
                setConfirmed(false);
              })
            }
          >
            预览规划影响
          </button>
        </>
      )}
      {preview && (
        <>
          <p>{preview.boundary}</p>
          <p>
            需复核章纲：
            {preview.affected_chapters
              .map((c) => `${c.position} ${c.title}`)
              .join("；")}
          </p>
          <p>
            同章位已有接受正文：
            {preview.accepted_at_positions.map((c) => c.title).join("；") ||
              "无"}
          </p>
          <label>
            <input
              type="checkbox"
              checked={confirmed}
              disabled={locked}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            已核对上述影响，只调整规划关联
          </label>
          <button
            disabled={locked || !confirmed}
            onClick={() =>
              void act(async () => {
                await api(base + "/workshop/mapping", "POST", {
                  request_id: pending.current,
                  operation,
                  unit_id: unit,
                  chapter_ids: chapters,
                  preview_hash: preview.preview_hash,
                  confirmed,
                });
                setPreview(undefined);
                setConfirmed(false);
                setPlan(await api(base + "/workshop/planning-state"));
                setNotice("规划关联已更新，原章纲和正文已保留。");
                await onChanged();
              })
            }
          >
            确认本次规划变更
          </button>
        </>
      )}
    </section>
  );
}
