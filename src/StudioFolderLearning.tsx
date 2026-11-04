import { useEffect, useRef, useState } from "react";
import { api, type Connection } from "./api";
import { defaultBudget, uid } from "./studio";
import PlainError from "./PlainError";

type Plan = {
  enabled: boolean;
  directory: string;
  analysis_allowed: boolean;
  remote_processing_allowed: boolean;
  model: string;
  max_calls: number;
  max_input_tokens: number;
  chunk_characters: number;
  encoding: string;
  budget: typeof defaultBudget;
};
type Job = {
  id: string;
  title: string;
  state: string;
  reason: string;
  outline_job_id: string | null;
  outline_completed: number;
  outline_total: number;
  learned_passages: number;
  total_passages: number;
};
type Status = {
  revision: number;
  plan: Plan;
  calls: number;
  estimated_input: number;
  jobs: Job[];
  topics: Record<string, string>;
  scan: { reason: string; imported: number } | null;
};
type Note = {
  call_id: string;
  snapshot_id: string;
  title: string;
  active: boolean;
  topic: string;
  case: {
    id: string;
    observation: string;
    interpretation: string;
    mechanism: string;
    genre_scope: string[];
    applicable_context: string[];
    counterexample: string;
    unknowns: string[];
    evidence: {
      chapter_id: string;
      exact_quote: string;
      start: number;
      end: number;
    }[];
  };
};
type Notes = {
  items: Note[];
  total_groups: number;
  offset: number;
  page_size: number;
};
const states: Record<string, string> = {
  queued: "待拆书",
  local_only: "已完成本地整理",
  processing: "正在逐步学习",
  completed: "已处理导入范围",
  waiting: "等待继续",
  unknown: "结果待核对，未重复调用",
  failed: "本步骤已停止",
  stale: "原文已有新版",
};

export default function StudioFolderLearning({
  base,
  disabled,
  onBusy,
  onChanged,
}: {
  base: string;
  disabled: boolean;
  onBusy: (value: boolean) => void;
  onChanged: () => Promise<void>;
}) {
  const [status, setStatus] = useState<Status>();
  const [plan, setPlan] = useState<Plan>();
  const [models, setModels] = useState<Connection["models"]>([]);
  const [notes, setNotes] = useState<Notes>();
  const [topic, setTopic] = useState("all");
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [reviewed, setReviewed] = useState<string[]>([]);
  const requests = useRef(new Map<string, string>());
  const dirtyRef = useRef(false);
  function requestId(payload: unknown) {
    const key = JSON.stringify(payload);
    if (!requests.current.has(key)) requests.current.set(key, uid());
    return requests.current.get(key)!;
  }
  useEffect(() => {
    let stopped = false;
    async function load() {
      try {
        const value = await api<Status>(`${base}/folder-learning`);
        if (!stopped) {
          setStatus(value);
          if (!dirtyRef.current) setPlan(value.plan);
        }
      } catch (e) {
        if (!stopped) setError(String(e));
      }
    }
    void load();
    void api<Connection>("/connection")
      .then((v) => {
        if (!stopped) setModels(v.models);
      })
      .catch((e) => {
        if (!stopped) setError(String(e));
      });
    const timer = setInterval(() => void load(), 10000);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [base]);
  useEffect(() => {
    onBusy(busy || dirty);
    return () => onBusy(false);
  }, [onBusy, busy, dirty]);
  async function refresh(offset = 0, filter = topic) {
    const value = await api<Status>(`${base}/folder-learning`);
    setStatus(value);
    if (!dirtyRef.current) setPlan(value.plan);
    setNotes(
      await api<Notes>(
        `${base}/folder-learning/knowledge?offset=${offset}&topic=${filter}`,
      ),
    );
  }
  function change(value: Partial<Plan>) {
    if (!plan) return;
    setPlan({ ...plan, ...value });
    setDirty(true);
    dirtyRef.current = true;
    setConfirmed(false);
  }
  async function act(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await fn();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="studio-aux">
      <summary>指定文件夹，自动拆书与学习</summary>
      <p>
        把小说全文放进指定文件夹，墨境会逐段拆解并保存写法笔记。软件开启并解锁时运行。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      {status && plan && (
        <>
          <fieldset disabled={busy || disabled}>
            <legend>学习来源</legend>
            <label>
              小说文件夹
              <input
                value={plan.directory}
                placeholder="填写保存小说全文的文件夹路径"
                onChange={(e) => change({ directory: e.target.value })}
              />
            </label>
            <small>
              只读取此文件夹第一层的 TXT、EPUB；单文件不超过 16
              MiB，不改动原文件。
            </small>
            <label>
              <input
                type="checkbox"
                checked={plan.analysis_allowed}
                onChange={(e) =>
                  change({
                    analysis_allowed: e.target.checked,
                    ...(!e.target.checked
                      ? { remote_processing_allowed: false }
                      : {}),
                  })
                }
              />
              我有权将此文件夹的小说用于研究
            </label>
            <label>
              <input
                type="checkbox"
                checked={plan.enabled}
                onChange={(e) => change({ enabled: e.target.checked })}
              />
              保存后自动检查新增或更新的小说
            </label>
            <label>
              <input
                type="checkbox"
                checked={plan.remote_processing_allowed}
                disabled={!plan.analysis_allowed}
                onChange={(e) =>
                  change({ remote_processing_allowed: e.target.checked })
                }
              />
              允许发送必要选段给模型，自动拆书并提炼知识
            </label>
            {plan.remote_processing_allowed && (
              <>
                <label>
                  学习使用的模型
                  <select
                    value={plan.model}
                    onChange={(e) => change({ model: e.target.value })}
                  >
                    <option value="">选择已连接的模型</option>
                    {models.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.name || m.id}
                      </option>
                    ))}
                  </select>
                </label>
                {!models.length && (
                  <p>请先在“AI 设置”连接模型；也可以暂时只启用本地整理。</p>
                )}
                <label>
                  本轮最多调用次数
                  <input
                    type="number"
                    min={1}
                    max={1000}
                    value={plan.max_calls}
                    onChange={(e) =>
                      change({ max_calls: Number(e.target.value) })
                    }
                  />
                </label>
                <label>
                  本轮输入额度上限（token）
                  <input
                    type="number"
                    min={1000}
                    max={10000000}
                    value={plan.max_input_tokens}
                    onChange={(e) =>
                      change({ max_input_tokens: Number(e.target.value) })
                    }
                  />
                </label>
                <p>
                  这是拆书和知识提炼合计的上限。暂停或重启不会重置；仍受 AI
                  设置中的账户额度约束。
                </p>
              </>
            )}
            <details>
              <summary>文件编码与分段设置</summary>
              <label>
                小说 TXT 编码
                <select
                  value={plan.encoding}
                  onChange={(e) => change({ encoding: e.target.value })}
                >
                  <option value="utf-8-sig">UTF-8（常用）</option>
                  <option value="utf-16">UTF-16</option>
                  <option value="gb18030">GB18030</option>
                </select>
              </label>
              <label>
                每段最多字符
                <input
                  type="number"
                  min={500}
                  max={6000}
                  value={plan.chunk_characters}
                  onChange={(e) =>
                    change({ chunk_characters: Number(e.target.value) })
                  }
                />
              </label>
            </details>
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              确认目录和使用范围；启用自动分析时，同意在上述额度内后台调用模型
            </label>
            <button
              disabled={
                !confirmed ||
                !plan.directory.trim() ||
                !plan.analysis_allowed ||
                (plan.remote_processing_allowed && !plan.model)
              }
              onClick={() =>
                void act(async () => {
                  const payload = {
                    expected_revision: status.revision,
                    plan,
                    confirmed: true,
                  };
                  await api(`${base}/folder-learning`, "PUT", {
                    ...payload,
                    request_id: requestId(payload),
                  });
                  dirtyRef.current = false;
                  setDirty(false);
                  setConfirmed(false);
                  await refresh();
                  setNotice(
                    "学习设置已保存。文件稳定后会自动处理；尚未确认的知识会标为候选。",
                  );
                })
              }
            >
              保存学习设置
            </button>
            {dirty && (
              <button
                onClick={() => {
                  setPlan(status.plan);
                  setDirty(false);
                  dirtyRef.current = false;
                  setConfirmed(false);
                }}
              >
                放弃本次设置修改
              </button>
            )}
          </fieldset>
          <div className="studio-actions">
            <button
              disabled={busy || disabled || dirty || !status.revision}
              onClick={() =>
                void act(async () => {
                  await api(`${base}/folder-learning/control`, "PUT", {
                    enabled: !status.plan.enabled,
                    expected_revision: status.revision,
                  });
                  await refresh();
                })
              }
            >
              {status.plan.enabled ? "暂停文件夹学习" : "继续文件夹学习"}
            </button>
            <button
              disabled={busy || disabled || dirty || !status.plan.enabled}
              onClick={() =>
                void act(async () => {
                  await api(`${base}/folder-learning/check`, "POST");
                  await refresh();
                  await onChanged();
                })
              }
            >
              立即检查并处理一步
            </button>
            <button
              disabled={busy || disabled || dirty}
              onClick={() => void act(() => refresh())}
            >
              刷新学习进度与知识
            </button>
          </div>
          <p>
            本轮已登记 {status.calls} 次调用。{status.scan?.reason}
          </p>
          {status.jobs.length === 0 && (
            <p>
              还没有学习任务。保存设置后，把小说放进目录，等待两次检查确认文件已保存完整。
            </p>
          )}
          {status.jobs.map((job) => (
            <details key={job.id} className="studio-card">
              <summary>
                {job.title} · {states[job.state] || "等待处理"}
              </summary>
              <p>
                拆书 {job.outline_completed}/{job.outline_total} 步；写法提炼{" "}
                {job.learned_passages}/{job.total_passages} 项（含跨章复核）。
              </p>
              <p>{job.reason}</p>
              {job.outline_job_id && (
                <p>
                  大纲、章纲、人物与线索可在下方“自动提取大纲、细纲与人物档案”中打开同一作品的任务查看。
                </p>
              )}
            </details>
          ))}
          <h3>积累的写作知识</h3>
          <p>
            自动提炼先作为候选，回读后可收入案例库。原文没有体现的设计不会编造。
          </p>
          <label>
            知识方向
            <select
              value={topic}
              disabled={busy || disabled || dirty}
              onChange={(e) => {
                setTopic(e.target.value);
                void act(() => refresh(0, e.target.value));
              }}
            >
              <option value="all">全部方向</option>
              {Object.entries(status.topics).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
              <option value="other">其他写法</option>
            </select>
          </label>
          {notes?.items.map((note) => (
            <details
              className="studio-card"
              key={`${note.call_id}:${note.case.id}`}
            >
              <summary>
                {status.topics[note.topic] || "其他写法"} ·{" "}
                {note.case.mechanism}
              </summary>
              <p>
                来源：{note.title} ·{" "}
                {note.active
                  ? "待核对的候选知识"
                  : "当前不能收录，仅保留历史供核对"}
              </p>
              <p>原文观察：{note.case.observation}</p>
              <p>分析：{note.case.interpretation}</p>
              <p>
                适用：{note.case.genre_scope.join("、")}；
                {note.case.applicable_context.join("；")}
              </p>
              <p>反例：{note.case.counterexample}</p>
              {note.case.unknowns.map((v, i) => (
                <p key={i}>待核实：{v}</p>
              ))}
              {note.case.evidence.map((e, i) => (
                <blockquote key={i}>
                  {e.exact_quote}
                  <small>
                    章节 {e.chapter_id} · 字符 {e.start}–{e.end}
                  </small>
                </blockquote>
              ))}
              <label>
                <input
                  type="checkbox"
                  disabled={busy || disabled || !note.active}
                  checked={reviewed.includes(`${note.call_id}:${note.case.id}`)}
                  onChange={(e) =>
                    setReviewed((v) =>
                      e.target.checked
                        ? [...v, `${note.call_id}:${note.case.id}`]
                        : v.filter(
                            (x) => x !== `${note.call_id}:${note.case.id}`,
                          ),
                    )
                  }
                />
                已回读引文、适用条件和反例
              </label>
              <button
                disabled={
                  busy ||
                  disabled ||
                  !note.active ||
                  !reviewed.includes(`${note.call_id}:${note.case.id}`)
                }
                onClick={() =>
                  void act(async () => {
                    const payload = {
                      call_id: note.call_id,
                      selected_ids: [note.case.id],
                      review_note:
                        "作者在文件夹学习页回读并确认所选写法、适用边界与反例。",
                      confirmed: true,
                    };
                    await api(`${base}/research-cases`, "POST", {
                      ...payload,
                      request_id: requestId(payload),
                    });
                    await onChanged();
                    setNotice("这条写法已收入案例库，可在创作时选择参考。");
                  })
                }
              >
                收录这条写法
              </button>
            </details>
          ))}
          {notes && (
            <div className="studio-actions">
              <button
                disabled={busy || disabled || dirty || notes.offset === 0}
                onClick={() =>
                  void act(() => refresh(Math.max(0, notes.offset - 20)))
                }
              >
                上一批知识
              </button>
              <button
                disabled={
                  busy ||
                  disabled ||
                  dirty ||
                  notes.offset + 20 >= notes.total_groups
                }
                onClick={() => void act(() => refresh(notes.offset + 20))}
              >
                下一批知识
              </button>
            </div>
          )}
          {notes && !notes.items.length && (
            <p>这批结果中暂时没有此方向的知识；可查看其他方向或下一批。</p>
          )}
        </>
      )}
    </details>
  );
}
