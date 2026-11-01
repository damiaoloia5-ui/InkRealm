import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api, exportText } from "./api";
import { studioBase, uid, type StudioState } from "./studio";
import { useCompositionGuard } from "./ime";
import type { WorkshopSeed } from "./workshop";
type Time = {
  axis: string | null;
  start: number | null;
  end: number | null;
  label: string;
};
type Disclosure = {
  audience: "reader" | "character";
  character_id: string | null;
  mode: string;
  visible_text: string;
  acquisition: string;
  story: Time;
  narrative: { chapter: number; scene: number };
};
type Card = {
  entity_id: string;
  entity_type: string;
  name: string;
  category: string;
  status: string;
  origin: string;
  source_note: string;
  body: string;
  story: Time;
  narrative: { chapter: number; scene: number };
  secret: boolean;
  reveal_plan: string;
  disclosures: Disclosure[];
  related_entity_ids: string[];
  conflict_notes: string[];
  rule: Record<string, string | string[]> | null;
  faction: Record<string, string | string[]> | null;
};
type Document = { cards: Card[] };
type Version = { id: string; document: Document; created_at: string };
type State = {
  revision: number;
  version_id: string | null;
  base_revision: number;
  memory_revision: number;
  selected: Version | null;
};
type Preview = {
  preview_hash: string;
  blockers: string[];
  prose_impacts: {
    assertion_id: string;
    statement: { predicate: string; value: string };
  }[];
  new_entities: unknown[];
  boundary: string;
};
const unknownTime = (): Time => ({
  axis: null,
  start: null,
  end: null,
  label: "尚未定位",
});
const emptyCard = (): Card => ({
  entity_id: uid(),
  entity_type: "other",
  name: "",
  category: "custom",
  status: "candidate",
  origin: "author",
  source_note: "作者原创设定",
  body: "",
  story: unknownTime(),
  narrative: { chapter: 1, scene: 1 },
  secret: false,
  reveal_plan: "",
  disclosures: [],
  related_entity_ids: [],
  conflict_notes: [],
  rule: null,
  faction: null,
});
const categories: Record<string, string> = {
  person: "人物",
  place: "地点",
  faction: "势力",
  item: "物品",
  ability: "能力",
  institution: "制度",
  culture: "文化",
  history: "历史",
  custom: "自定义",
};
const types: Record<string, string> = {
  character: "人物",
  place: "地点",
  organization: "组织",
  object: "物件",
  event: "事件",
  other: "其他",
};
const ruleLabels: Record<string, string> = {
  action: "允许的行动",
  prerequisite: "前提",
  limit: "限制",
  cost: "代价",
  exception: "例外",
  scope: "适用范围",
  forbidden_action_tags: "明确禁止的动作标签（每行一个，精确匹配）",
};
const factionLabels: Record<string, string> = {
  goals: "目标",
  resources: "资源",
  limits: "限制",
  internal_conflicts: "内部矛盾",
  public_stance: "公开立场",
  interests: "利益",
  debts: "债务",
  territory: "领地",
};

function TimeEditor({
  value,
  onChange,
  disabled,
}: {
  value: Time;
  onChange: (t: Time) => void;
  disabled: boolean;
}) {
  return (
    <fieldset>
      <legend>故事时间</legend>
      <label>
        用自己的话描述时间
        <input
          value={value.label}
          placeholder="例如：入学那年夏天；时间还没想好也可以"
          readOnly={disabled}
          onChange={(e) => onChange({ ...value, label: e.target.value })}
        />
      </label>
      <details>
        <summary>精确记录时间（可选）</summary>
        <p>
          需要比较事件先后时再填写。同一条时间线应使用相同单位，例如都按故事开始后的天数记录。
        </p>
        <label>
          时间线名称（留空表示未知）
          <input
            value={value.axis ?? ""}
            readOnly={disabled}
            onChange={(e) =>
              onChange({
                ...value,
                axis: e.target.value || null,
                start: e.target.value ? (value.start ?? 0) : null,
                end: null,
              })
            }
          />
        </label>
        {value.axis && (
          <>
            <label>
              从什么时间开始
              <input
                type="number"
                min={0}
                value={value.start ?? 0}
                disabled={disabled}
                onChange={(e) =>
                  onChange({ ...value, start: Number(e.target.value) })
                }
              />
            </label>
            <label>
              到什么时间结束（不包含这个时间；未结束可留空）
              <input
                type="number"
                min={0}
                value={value.end ?? ""}
                disabled={disabled}
                onChange={(e) =>
                  onChange({
                    ...value,
                    end: e.target.value ? Number(e.target.value) : null,
                  })
                }
              />
            </label>
          </>
        )}
      </details>
    </fieldset>
  );
}

export default function StudioWorld({
  state,
  onBusy,
  onChanged,
  onWorkshop,
  onExplore,
}: {
  state: StudioState;
  onBusy: (v: boolean) => void;
  onChanged: () => Promise<void>;
  onWorkshop: (seed: WorkshopSeed) => void;
  onExplore: (entity: {
    id: string;
    name: string;
    entity_type: string;
  }) => void;
}) {
  const base = studioBase(state.project),
    path = base + "/workshop/world",
    ime = useCompositionGuard();
  const [world, setWorld] = useState<State>(),
    [document, setDocument] = useState<Document>({ cards: [] }),
    [saved, setSaved] = useState<Version>();
  const [versions, setVersions] = useState<
      { id: string; created_at: string }[]
    >([]),
    [index, setIndex] = useState(0),
    [search, setSearch] = useState("");
  const [entities, setEntities] = useState<
      { id: string; name: string; entity_type: string }[]
    >([]),
    [entitySearch, setEntitySearch] = useState("");
  const [busy, setBusy] = useState(false),
    [dirty, setDirty] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useState("");
  const [preview, setPreview] = useState<Preview>(),
    [note, setNote] = useState(""),
    [confirm, setConfirm] = useState(false);
  const [policy, setPolicy] = useState("author"),
    [character, setCharacter] = useState(""),
    [viewAxis, setViewAxis] = useState("主时间线"),
    [viewAt, setViewAt] = useState(0),
    [viewChapter, setViewChapter] = useState(1),
    [view, setView] = useState<unknown>();
  const pending = useRef<{ key: string; id: string } | undefined>(undefined);
  const locked = busy || ime.composing,
    card = document.cards[index];
  async function refresh() {
    const [s, v] = await Promise.all([
      api<State>(path + "/state"),
      api<{ id: string; created_at: string }[]>(path + "/versions"),
    ]);
    setWorld(s);
    setVersions(v);
    return s;
  }
  useEffect(() => {
    let active = true;
    void Promise.all([
      api<State>(path + "/state"),
      api<{ id: string; created_at: string }[]>(path + "/versions"),
    ])
      .then(([s, v]) => {
        if (active) {
          setWorld(s);
          setVersions(v);
          setDocument(s.selected?.document ?? { cards: [] });
          setSaved(s.selected ?? undefined);
        }
      })
      .catch((e) => {
        if (active) setError(String(e));
      });
    return () => {
      active = false;
    };
  }, [path]);
  useEffect(() => {
    onBusy(busy || dirty || ime.composing);
    return () => onBusy(false);
  }, [busy, dirty, ime.composing, onBusy]);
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
  function edit(change: Partial<Card>) {
    if (!card) return;
    setDocument({
      cards: document.cards.map((c, i) =>
        i === index ? { ...c, ...change } : c,
      ),
    });
    setDirty(true);
    setPreview(undefined);
    pending.current = undefined;
  }
  function requestId(key: string) {
    if (pending.current?.key !== key) pending.current = { key, id: uid() };
    return pending.current.id;
  }
  function add(existing?: { id: string; name: string; entity_type: string }) {
    if (existing && document.cards.some((c) => c.entity_id === existing.id)) {
      setIndex(document.cards.findIndex((c) => c.entity_id === existing.id));
      return;
    }
    const next = {
      ...emptyCard(),
      ...(existing
        ? {
            entity_id: existing.id,
            name: existing.name,
            entity_type: existing.entity_type,
          }
        : {}),
    };
    setDocument({ cards: [...document.cards, next] });
    setIndex(document.cards.length);
    setDirty(true);
    setPreview(undefined);
  }
  function changeDisclosure(i: number, patch: Partial<Disclosure>) {
    edit({
      disclosures: card.disclosures.map((d, n) =>
        n === i ? { ...d, ...patch } : d,
      ),
    });
  }
  const characterOptions = [
    ...entities.filter((e) => e.entity_type === "character"),
    ...document.cards
      .filter(
        (c) =>
          c.entity_type === "character" &&
          !entities.some((e) => e.id === c.entity_id),
      )
      .map((c) => ({
        id: c.entity_id,
        name: c.name,
        entity_type: c.entity_type,
      })),
  ];
  return (
    <section className="studio-panel" {...ime.handlers}>
      <h2>世界与人物资料</h2>
      <p>
        沿用正式记忆的人物、地点编号。作者设定、外部候选和已接受正文分开显示；保存资料不代表故事已经发生。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <label>
        搜索当前资料
        <input
          value={search}
          readOnly={busy}
          onChange={(e) => setSearch(e.target.value)}
        />
      </label>
      <div className="studio-toolbar">
        {document.cards
          .map((c, i) => ({ c, i }))
          .filter(({ c }) =>
            (c.name + c.body + categories[c.category]).includes(search),
          )
          .map(({ c, i }) => (
            <button
              key={c.entity_id}
              disabled={locked}
              aria-pressed={index === i}
              onClick={() => setIndex(i)}
            >
              {c.name || "未命名"} ·{" "}
              {c.status === "author_confirmed"
                ? !dirty && saved?.id === world?.version_id
                  ? "已采用设定"
                  : "待采用设定"
                : "待考虑"}
            </button>
          ))}
        <button
          disabled={locked || document.cards.length >= 1000}
          onClick={() => add()}
        >
          新资料卡
        </button>
      </div>
      <details>
        <summary>关联现有人物或事物</summary>
        <label>
          查找故事中已有的人物或事物
          <input
            value={entitySearch}
            readOnly={busy}
            onChange={(e) => setEntitySearch(e.target.value)}
          />
        </label>
        <button
          disabled={locked}
          onClick={() =>
            void act(async () => {
              const result = await api<{ items: typeof entities }>(
                `${base}/memory-explorer-options?search=${encodeURIComponent(entitySearch)}`,
              );
              setEntities(result.items);
            })
          }
        >
          查找
        </button>
        {entities.map((e) => (
          <button key={e.id} disabled={locked} onClick={() => add(e)}>
            {e.name} · {types[e.entity_type]}
          </button>
        ))}
        <p>
          重名不会自动合并。已存在的名字或类型要变更时，使用正式记忆的别名及审查流程。
        </p>
      </details>
      {card && (
        <>
          <h3>{card.name || "编辑资料"}</h3>
          <button
            disabled={
              locked ||
              dirty ||
              saved?.id !== world?.version_id ||
              card.status !== "author_confirmed"
            }
            onClick={() =>
              onWorkshop({
                project_id: state.project.id,
                entity: {
                  id: card.entity_id,
                  name: card.name,
                  entity_type: card.entity_type,
                },
                axis: card.story.axis,
                at: card.story.start,
                chapter: card.narrative.chapter,
                goal:
                  card.category === "faction"
                    ? `在作者指定的故事时间步，提出“${card.name}”可能采取的行动。核对目标、资源、限制与债务；仅给候选，不推进事实。`
                    : `围绕“${card.name}”设计可能发生的事件，承接已有关系、规则与未解决问题。`,
              })
            }
          >
            {card.category === "faction"
              ? "构思这个时间步的势力行动"
              : "从此对象构思事件"}
          </button>
          <button
            disabled={
              locked ||
              dirty ||
              saved?.id !== world?.version_id ||
              card.status !== "author_confirmed"
            }
            onClick={() =>
              onExplore({
                id: card.entity_id,
                name: card.name,
                entity_type: card.entity_type,
              })
            }
          >
            查看同一人物或事物的关系与正文时间线
          </button>
          {card.related_entity_ids.length > 0 && (
            <details>
              <summary>关联世界资料（作者设定）</summary>
              {card.related_entity_ids.map((id) => {
                const n = document.cards.findIndex((c) => c.entity_id === id);
                return n < 0 ? (
                  <p key={id}>
                    关联正式人物或事物 {id.slice(0, 8)}，可在记忆页查询。
                  </p>
                ) : (
                  <button
                    key={id}
                    disabled={locked || dirty}
                    onClick={() => setIndex(n)}
                  >
                    {document.cards[n].name} · {document.cards[n].story.label}
                  </button>
                );
              })}
            </details>
          )}
          <label>
            名称
            <input
              value={card.name}
              readOnly={busy}
              onChange={(e) => edit({ name: e.target.value })}
            />
          </label>
          <label>
            资料类型
            <select
              value={card.entity_type}
              disabled={locked}
              onChange={(e) => edit({ entity_type: e.target.value })}
            >
              {Object.entries(types).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label>
            资料类别
            <select
              value={card.category}
              disabled={locked}
              onChange={(e) => edit({ category: e.target.value })}
            >
              {Object.entries(categories).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label>
            作者掌握的完整设定
            <textarea
              value={card.body}
              readOnly={busy}
              onChange={(e) => edit({ body: e.target.value })}
            />
          </label>
          <label>
            来源说明
            <input
              value={card.source_note}
              readOnly={busy}
              onChange={(e) => edit({ source_note: e.target.value })}
            />
          </label>
          <p>
            来源类别：
            {card.origin === "author"
              ? "作者原创"
              : card.origin === "model_proposal"
                ? "模型提议"
                : "导入候选"}
            ；这里没有正文证据，不会伪造引文。
          </p>
          <label>
            <input
              type="checkbox"
              checked={card.status === "author_confirmed"}
              disabled={locked}
              onChange={(e) =>
                edit({
                  status: e.target.checked ? "author_confirmed" : "candidate",
                })
              }
            />
            本版本采用时将此卡确认为作者设定
          </label>
          <TimeEditor
            value={card.story}
            onChange={(t) => edit({ story: t })}
            disabled={busy}
          />
          <label>
            在第几章出现
            <input
              type="number"
              min={1}
              value={card.narrative.chapter}
              disabled={locked}
              onChange={(e) =>
                edit({
                  narrative: {
                    ...card.narrative,
                    chapter: Number(e.target.value),
                  },
                })
              }
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={card.secret}
              disabled={locked}
              onChange={(e) => edit({ secret: e.target.checked })}
            />
            包含作者秘密
          </label>
          <label>
            作者计划何时、如何揭露
            <textarea
              value={card.reveal_plan}
              readOnly={busy}
              onChange={(e) => edit({ reveal_plan: e.target.value })}
            />
          </label>
          <h4>人物与读者能知道的内容</h4>
          <p>
            只披露这里明确填写的文字；未知时间不会猜测为已知。误信、怀疑与客观真相分别保留。
          </p>
          {card.disclosures.map((d, i) => (
            <fieldset key={i}>
              <legend>披露 {i + 1}</legend>
              <label>
                对象
                <select
                  value={d.audience}
                  disabled={locked}
                  onChange={(e) =>
                    changeDisclosure(i, {
                      audience: e.target.value as Disclosure["audience"],
                      character_id:
                        e.target.value === "reader"
                          ? null
                          : (characterOptions[0]?.id ?? null),
                    })
                  }
                >
                  <option value="reader">读者</option>
                  <option value="character">人物</option>
                </select>
              </label>
              {d.audience === "character" && (
                <label>
                  人物
                  <select
                    value={d.character_id ?? ""}
                    disabled={locked}
                    onChange={(e) =>
                      changeDisclosure(i, {
                        character_id: e.target.value || null,
                      })
                    }
                  >
                    <option value="">选择角色</option>
                    {characterOptions.map((e) => (
                      <option key={e.id} value={e.id}>
                        {e.name}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <label>
                认知状态
                <select
                  value={d.mode}
                  disabled={locked}
                  onChange={(e) =>
                    changeDisclosure(i, { mode: e.target.value })
                  }
                >
                  {Object.entries({
                    known: "已知",
                    believed: "相信",
                    suspected: "怀疑",
                    misunderstood: "误解",
                    unknown: "未知",
                  }).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                该视角实际能看到的文字
                <textarea
                  value={d.visible_text}
                  readOnly={busy}
                  onChange={(e) =>
                    changeDisclosure(i, { visible_text: e.target.value })
                  }
                />
              </label>
              <label>
                获得途径／作者初始设定依据
                <input
                  value={d.acquisition}
                  readOnly={busy}
                  onChange={(e) =>
                    changeDisclosure(i, { acquisition: e.target.value })
                  }
                />
              </label>
              <TimeEditor
                value={d.story}
                onChange={(t) => changeDisclosure(i, { story: t })}
                disabled={busy}
              />
              <label>
                读到第几章后可见
                <input
                  type="number"
                  min={1}
                  value={d.narrative.chapter}
                  disabled={locked}
                  onChange={(e) =>
                    changeDisclosure(i, {
                      narrative: {
                        ...d.narrative,
                        chapter: Number(e.target.value),
                      },
                    })
                  }
                />
              </label>
              <button
                disabled={locked}
                onClick={() =>
                  edit({
                    disclosures: card.disclosures.filter((_, n) => n !== i),
                  })
                }
              >
                移除此披露安排
              </button>
            </fieldset>
          ))}
          <button
            disabled={locked || card.disclosures.length >= 64}
            onClick={() =>
              edit({
                disclosures: [
                  ...card.disclosures,
                  {
                    audience: "reader",
                    character_id: null,
                    mode: "unknown",
                    visible_text: "尚未知晓",
                    acquisition: "尚未安排获取途径",
                    story: unknownTime(),
                    narrative: { chapter: 1, scene: 1 },
                  },
                ],
              })
            }
          >
            增加披露安排
          </button>
          <details>
            <summary>规则与势力资料</summary>
            <button
              disabled={locked || !!card.rule}
              onClick={() =>
                edit({
                  rule: {
                    action: "",
                    prerequisite: "",
                    limit: "",
                    cost: "",
                    exception: "无已知例外",
                    scope: "",
                    forbidden_action_tags: [],
                  },
                })
              }
            >
              添加规则
            </button>
            {card.rule &&
              Object.entries(ruleLabels).map(([k, l]) => (
                <label key={k}>
                  {l}
                  <textarea
                    value={
                      Array.isArray(card.rule![k])
                        ? (card.rule![k] as string[]).join("\n")
                        : (card.rule![k] as string)
                    }
                    readOnly={busy}
                    onChange={(e) =>
                      edit({
                        rule: {
                          ...card.rule,
                          [k]:
                            k === "forbidden_action_tags"
                              ? e.target.value.split("\n")
                              : e.target.value,
                        },
                      })
                    }
                  />
                </label>
              ))}
            <button
              disabled={locked || !!card.faction}
              onClick={() =>
                edit({
                  faction: {
                    goals: [],
                    resources: [],
                    limits: [],
                    internal_conflicts: [],
                    public_stance: "",
                    interests: [],
                    debts: [],
                    territory: [],
                  },
                })
              }
            >
              添加势力资料
            </button>
            {card.faction &&
              Object.entries(factionLabels).map(([k, l]) => (
                <label key={k}>
                  {l}
                  <textarea
                    value={
                      Array.isArray(card.faction![k])
                        ? (card.faction![k] as string[]).join("\n")
                        : (card.faction![k] as string)
                    }
                    readOnly={busy}
                    onChange={(e) =>
                      edit({
                        faction: {
                          ...card.faction,
                          [k]:
                            k === "public_stance"
                              ? e.target.value
                              : e.target.value.split("\n"),
                        },
                      })
                    }
                  />
                </label>
              ))}
            <p>
              势力不会自行推进时间或自动发动事件。明确安排目标与时点后，在事件工坊提出行动候选。
            </p>
          </details>
          <label>
            与已有正文的影响核对（每行一项）
            <textarea
              value={card.conflict_notes.join("\n")}
              readOnly={busy}
              onChange={(e) =>
                edit({ conflict_notes: e.target.value.split("\n") })
              }
            />
          </label>
        </>
      )}
      <div className="studio-toolbar">
        <button
          disabled={locked || !world}
          onClick={() =>
            void act(async () => {
              if (!world) return;
              const clean = structuredClone(document);
              for (const c of clean.cards) {
                c.conflict_notes = c.conflict_notes.filter((s) => s.trim());
                for (const block of [c.rule, c.faction])
                  if (block)
                    for (const key in block)
                      if (Array.isArray(block[key]))
                        block[key] = (block[key] as string[]).filter((s) =>
                          s.trim(),
                        );
              }
              const packet = {
                parent_id: saved?.id ?? world.version_id,
                expected_revision: world.revision,
                base_revision: world.base_revision,
                memory_revision: world.memory_revision,
                document: clean,
              };
              const v = await api<Version>(path + "/versions", "POST", {
                ...packet,
                request_id: requestId(JSON.stringify(packet)),
              });
              setDocument(v.document);
              setSaved(v);
              setDirty(false);
              setPreview(undefined);
              await refresh();
              setNotice("世界资料草案已保存，尚未采用。");
            })
          }
        >
          保存世界资料版本
        </button>
        <button
          disabled={locked || dirty || !saved}
          onClick={() =>
            void act(async () => {
              setPreview(
                await api<Preview>(path + "/preview?version_id=" + saved!.id),
              );
              setConfirm(false);
            })
          }
        >
          预览设定影响
        </button>
        <button
          disabled={locked || dirty || !world?.version_id}
          onClick={() =>
            void act(async () => {
              setSaved(undefined);
              setPreview(await api<Preview>(path + "/preview"));
              setConfirm(false);
            })
          }
        >
          预览撤下全部作者设定
        </button>
      </div>
      {preview && (
        <div>
          <p>{preview.boundary}</p>
          <p>将新增 {preview.new_entities.length} 份人物或事物资料。</p>
          {preview.blockers.map((s, i) => (
            <p key={i}>{s}</p>
          ))}
          {preview.prose_impacts.map((p) => (
            <p key={p.assertion_id}>
              正文已有声明：{p.statement.predicate} · {p.statement.value}
            </p>
          ))}
          <label>
            核对说明
            <textarea
              value={note}
              readOnly={busy}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={confirm}
              disabled={locked}
              onChange={(e) => setConfirm(e.target.checked)}
            />
            确认此次采用或撤下，不改写正文
          </label>
          <button
            disabled={
              locked ||
              dirty ||
              !confirm ||
              !note.trim() ||
              !!preview.blockers.length
            }
            onClick={() =>
              void act(async () => {
                const packet = {
                  version_id: saved?.id ?? null,
                  expected_revision: world!.revision,
                  preview_hash: preview.preview_hash,
                  note,
                  confirmed: true,
                };
                await api(path + "/select", "POST", {
                  ...packet,
                  request_id: requestId(JSON.stringify(packet)),
                });
                const s = await refresh();
                setDocument(s.selected?.document ?? { cards: [] });
                setSaved(s.selected ?? undefined);
                setPreview(undefined);
                setConfirm(false);
                setNotice("作者设定已更新；正式记忆已标记需要重新核对。");
                await onChanged();
              })
            }
          >
            确认应用
          </button>
        </div>
      )}
      <details>
        <summary>检查人物／读者可见内容并导出</summary>
        <label>
          视角
          <select
            value={policy}
            disabled={locked}
            onChange={(e) => {
              setPolicy(e.target.value);
              setView(undefined);
            }}
          >
            <option value="author">作者完整资料</option>
            <option value="character">指定人物</option>
            <option value="reader">读者</option>
          </select>
        </label>
        {policy === "character" && (
          <label>
            人物
            <select
              value={character}
              disabled={locked}
              onChange={(e) => {
                setCharacter(e.target.value);
                setView(undefined);
              }}
            >
              <option value="">选择角色</option>
              {characterOptions.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          时间轴
          <input
            value={viewAxis}
            readOnly={busy}
            onChange={(e) => {
              setViewAxis(e.target.value);
              setView(undefined);
            }}
          />
        </label>
        <label>
          时间点
          <input
            type="number"
            min={0}
            value={viewAt}
            disabled={locked}
            onChange={(e) => {
              setViewAt(Number(e.target.value));
              setView(undefined);
            }}
          />
        </label>
        <label>
          在第几章出现
          <input
            type="number"
            min={1}
            value={viewChapter}
            disabled={locked}
            onChange={(e) => {
              setViewChapter(Number(e.target.value));
              setView(undefined);
            }}
          />
        </label>
        <button
          disabled={locked || (policy === "character" && !character)}
          onClick={() =>
            void act(async () =>
              setView(
                await api(path + "/view", "POST", {
                  policy,
                  character_id: policy === "character" ? character : null,
                  story_axis: viewAxis || null,
                  story_at: viewAxis ? viewAt : null,
                  narrative: { chapter: viewChapter, scene: 1 },
                }),
              ),
            )
          }
        >
          由服务端筛选后预览
        </button>
        {view !== undefined && (
          <>
            <pre>{JSON.stringify(view, null, 2)}</pre>
            <button
              disabled={locked}
              onClick={() =>
                exportText("世界资料-" + policy, JSON.stringify(view, null, 2))
              }
            >
              导出当前视角
            </button>
          </>
        )}
      </details>
      <h3>资料版本</h3>
      {versions.map((v) => (
        <button
          key={v.id}
          disabled={locked || dirty}
          onClick={() =>
            void act(async () => {
              const item = await api<Version>(path + "/versions/" + v.id);
              setSaved(item);
              setDocument(item.document);
              setIndex(0);
              setPreview(undefined);
            })
          }
        >
          {v.created_at} · {v.id.slice(0, 8)}
        </button>
      ))}
      <button
        disabled={locked}
        onClick={() => {
          setDocument(world?.selected?.document ?? { cards: [] });
          setSaved(world?.selected ?? undefined);
          setDirty(false);
          setPreview(undefined);
        }}
      >
        放弃未保存编辑，回到已采用设定
      </button>
    </section>
  );
}
