import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api, stream, type Connection } from "./api";
import StudioResearchChoice, {
  type ResearchChoice,
} from "./StudioResearchChoice";
import LongformPhaseBinding, {
  type PhaseBinding,
} from "./LongformPhaseBinding";
import {
  command,
  defaultBudget,
  studioBase,
  uid,
  type Chapter,
  type ChapterState,
  type StudioState,
} from "./studio";
type MemoryRecord = {
  id: string;
  kind: string;
  name?: string;
  predicate?: string;
  value?: string;
  [key: string]: unknown;
};
type Result = {
  call: { id: string };
  workflow_current: boolean;
  proposal?: {
    output: {
      plan_candidate?: unknown;
      memory_candidate?: { records: MemoryRecord[]; unresolved: string[] };
    };
  };
};
export default function StudioAuxiliaryPanel({
  kind,
  state,
  chapter,
  onBusy,
  onChanged,
}: {
  kind: "planning" | "memory";
  state: StudioState;
  chapter?: Chapter;
  onBusy: (v: boolean) => void;
  onChanged: () => Promise<void>;
}) {
  const base = studioBase(state.project);
  const [model, setModel] = useState("");
  const [models, setModels] = useState<Connection["models"]>([]);
  const [seed, setSeed] = useState("");
  const [audience, setAudience] = useState("");
  const [research, setResearch] = useState<ResearchChoice | null>(null);
  const [profile, setProfile] = useState("");
  const [longformBinding, setLongformBinding] = useState<PhaseBinding>();
  useEffect(() => setLongformBinding(undefined), [base, kind]);
  const [consent, setConsent] = useState(false);
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(1000);
  const [existing, setExisting] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [prepared, setPrepared] = useState<{
    scope_hash: string;
    body: Record<string, unknown>;
  }>();
  const [result, setResult] = useState<Result>();
  const [selected, setSelected] = useState<string[]>([]);
  const [confirmedFacts, setConfirmedFacts] = useState<string[]>([]);
  const [confirmed, setConfirmed] = useState(false);
  const [restoreId, setRestoreId] = useState("");
  const abort = useRef<AbortController | null>(null);
  const runKey = useRef(uid());
  const versionId = useRef(uid());
  useEffect(() => {
    let cancelled = false;
    void api<Connection>("/connection")
      .then((c) => {
        if (!cancelled) {
          setModels(c.models);
          setModel(c.models[0]?.id ?? "");
        }
      })
      .catch((e) => {
        if (!cancelled) setError(String(e));
      });
    return () => {
      cancelled = true;
      abort.current?.abort();
    };
  }, []);
  async function act(task: () => Promise<void>) {
    setBusy(true);
    onBusy(true);
    setError("");
    try {
      await task();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }
  async function restore(callId: string) {
    const restored = await api<Result>(`${base}/runs/${callId}`);
    if (result?.call.id !== restored.call.id) versionId.current = uid();
    setResult(restored);
    setRestoreId(callId);
    setSelected([]);
    setConfirmedFacts([]);
    setConfirmed(false);
  }
  const proposal = result?.proposal?.output;
  return (
    <details className="studio-aux">
      <summary>
        {kind === "planning"
          ? "从脑洞生成规划候选"
          : "从当前已接受章节增量提取记忆"}
      </summary>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy}>
        <legend>
          {kind === "planning" ? "构思输入" : "只读取指定章节与选区"}
        </legend>
        {kind === "planning" ? (
          <>
            <StudioResearchChoice
              base={base}
              value={research}
              onChange={(value) => {
                setResearch(value);
                setPrepared(undefined);
              }}
            />
            <label>
              脑洞
              <textarea
                value={seed}
                onChange={(e) => {
                  setSeed(e.target.value);
                  setPrepared(undefined);
                }}
                maxLength={4000}
              />
            </label>
            <label>
              目标读者
              <input
                value={audience}
                onChange={(e) => {
                  setAudience(e.target.value);
                  setPrepared(undefined);
                }}
                maxLength={4000}
              />
            </label>
          </>
        ) : (
          <>
            <p>章节：{chapter?.title ?? "请先选择章节"}</p>
            <label>
              提取开始
              <input
                type="number"
                min={0}
                value={start}
                onChange={(e) => {
                  setStart(Number(e.target.value));
                  setPrepared(undefined);
                }}
              />
            </label>
            <label>
              提取结束
              <input
                type="number"
                min={1}
                value={end}
                onChange={(e) => {
                  setEnd(Number(e.target.value));
                  setPrepared(undefined);
                }}
              />
            </label>
            <label>
              需要关联的已有记忆 ID（每行一个）
              <textarea
                value={existing}
                onChange={(e) => {
                  setExisting(e.target.value);
                  setPrepared(undefined);
                }}
              />
            </label>
          </>
        )}
        <label>
          模型
          <select
            value={model}
            onChange={(e) => {
              setModel(e.target.value);
              setPrepared(undefined);
              setProfile("");
            }}
          >
            <option value="">先连接模型</option>
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name || m.id}
              </option>
            ))}
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={consent}
            onChange={(e) => setConsent(e.target.checked)}
          />
          允许本作品进行此项实验，最多 2 次调用、100,000 输入预算
        </label>
        <button
          disabled={!consent || !model}
          onClick={() =>
            void act(async () => {
              const p = await api<{ profile_id: string }>(
                `${base}/experiments`,
                "POST",
                {
                  model,
                  task_types: [
                    kind === "planning" ? "story_planning" : "memory_extract",
                  ],
                  max_calls: 2,
                  max_input_tokens: 100000,
                  confirmed: true,
                },
              );
              setProfile(p.profile_id);
            })
          }
        >
          授权本项实验
        </button>
        <button
          disabled={
            !model ||
            (kind === "planning" ? !seed.trim() || !audience.trim() : !chapter)
          }
          onClick={() =>
            void act(async () => {
              let fields: Record<string, unknown> = { seed, audience };
              if (kind === "planning") {
                const rules = await api<{ current: { id: string } | null }>(
                  `${base}/writing-rules`,
                );
                if (rules.current) fields.writing_rules_id = rules.current.id;
                if (research) fields.research_choice = research;
              }
              if (kind === "memory" && chapter) {
                const c = await api<ChapterState>(
                  `${base}/chapters/${chapter.id}`,
                );
                fields = {
                  chapter_id: chapter.id,
                  version_id: c.acceptance.current_version,
                  ranges: [{ start, end }],
                  existing_ids: existing.trim()
                    ? existing.trim().split(/\s+/)
                    : [],
                };
              }
              const body = {
                stage: kind,
                model,
                budget: defaultBudget,
                ...fields,
              };
              const value = await api<{ scope_hash: string }>(
                `${base}/runs/prepare`,
                "POST",
                body,
              );
              setPrepared({ ...value, body });
              runKey.current = uid();
              setNotice("固定输入已准备，尚未派发。");
            })
          }
        >
          准备输入
        </button>
      </fieldset>
      {kind === "memory" && (
        <LongformPhaseBinding
          key={`${base}:${kind}`}
          base={base}
          stage={kind}
          disabled={busy}
          onChange={(value) => {
            setLongformBinding(value);
            runKey.current = uid();
          }}
        />
      )}
      <button
        disabled={busy || !prepared || !profile}
        onClick={() =>
          void act(async () => {
            if (!prepared) return;
            abort.current = new AbortController();
            let callId = "";
            try {
              await stream(
                `${base}/runs/execute`,
                abort.current.signal,
                (e) => {
                  if (e.skill_call_id) callId = e.skill_call_id;
                  if (e.message) setNotice(e.message);
                },
                {
                  ...prepared.body,
                  profile_id: profile,
                  scope_hash: prepared.scope_hash,
                  request_key: runKey.current,
                  confirmed: true,
                  ...(kind === "memory" && longformBinding
                    ? { longform_binding: longformBinding }
                    : {}),
                },
              );
            } finally {
              if (callId) await restore(callId);
            }
          })
        }
      >
        确认开始本项调用
      </button>
      <button disabled={!busy} onClick={() => abort.current?.abort()}>
        停止本项调用
      </button>
      {proposal?.plan_candidate != null && (
        <>
          <pre>{JSON.stringify(proposal.plan_candidate, null, 2)}</pre>
          <button
            disabled={busy || !result?.workflow_current}
            onClick={() =>
              void act(async () => {
                await command(
                  `${base}/runs/${result?.call.id}/plan-candidate`,
                  { version_id: versionId.current },
                );
                await onChanged();
                setNotice("规划候选已保存；请到灵感与规划中阅读、修改并选用。");
              })
            }
          >
            保存规划候选
          </button>
        </>
      )}
      {proposal?.memory_candidate && (
        <>
          <p>
            歧义：
            {proposal.memory_candidate.unresolved.join("；") ||
              "模型未报告歧义，仍需作者核对。"}
          </p>
          {proposal.memory_candidate.records.map((record) => (
            <div className="studio-review" key={record.id}>
              <label>
                <input
                  type="checkbox"
                  checked={selected.includes(record.id)}
                  onChange={(e) =>
                    setSelected(
                      e.target.checked
                        ? [...selected, record.id]
                        : selected.filter((id) => id !== record.id),
                    )
                  }
                />
                选择此记忆：{record.name || record.predicate || record.kind}
              </label>
              <pre>{JSON.stringify(record, null, 2)}</pre>
              {record.kind === "assertion" && (
                <label>
                  <input
                    type="checkbox"
                    checked={confirmedFacts.includes(record.id)}
                    onChange={(e) =>
                      setConfirmedFacts(
                        e.target.checked
                          ? [...confirmedFacts, record.id]
                          : confirmedFacts.filter((id) => id !== record.id),
                      )
                    }
                  />
                  确认这条声明（推断与规划仍不能升级为事实）
                </label>
              )}
            </div>
          ))}
          <label>
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            已核对所选项的引文、依赖、事实状态及人物认知
          </label>
          <button
            disabled={
              busy ||
              !confirmed ||
              !selected.length ||
              !result?.workflow_current
            }
            onClick={() =>
              void act(async () => {
                await command(
                  `${base}/runs/${result?.call.id}/memory-acceptance`,
                  {
                    selected_ids: selected,
                    confirm_assertion_ids: confirmedFacts.filter((id) =>
                      selected.includes(id),
                    ),
                    author_confirmed: true,
                  },
                );
                await onChanged();
                setConfirmed(false);
                setNotice(
                  "已保存选中的记忆。请继续对照原文、检查事件前后是否一致，再确认使用。",
                );
              })
            }
          >
            保存选中的记忆
          </button>
        </>
      )}
      <label>
        恢复已有调用 ID
        <input
          value={restoreId}
          onChange={(e) => setRestoreId(e.target.value)}
        />
      </label>
      <button
        disabled={busy || !restoreId}
        onClick={() => void act(() => restore(restoreId))}
      >
        读取已有结果
      </button>
    </details>
  );
}
