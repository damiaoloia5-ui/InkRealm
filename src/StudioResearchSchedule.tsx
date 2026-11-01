import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";

type Book = {
  database: string;
  local_book_id: string;
  analysis_allowed: boolean;
  remote_processing_allowed: boolean;
};
type Plan = {
  enabled: boolean;
  weekday: number;
  hour: number;
  minute: number;
  books: Book[];
  max_books: number;
  max_new_chapters: number;
  max_input_bytes: number;
  max_runtime_seconds: number;
  max_retries: number;
};
type Run = {
  id: string;
  due: string;
  state: string;
  input_bytes: number;
  new_chapters: number;
  unselected_books: number;
  reason?: string;
  items: {
    book: Book;
    state: string;
    attempts: number;
    snapshot_id: string | null;
    new_chapters?: number;
    reused_chapters?: number;
    errors: { code: string; message: string }[];
  }[];
};
type Status = { revision: number; plan: Plan; runs: Run[] };
const labels: Record<string, string> = {
  queued: "等待处理",
  collecting: "收集中",
  collected: "资料已保存",
  partial: "部分成功",
  paused_budget: "预算暂停",
  pending: "等待处理",
  reading: "读取中",
  failed: "失败",
  needs_input: "需要处理来源权限",
};

export default function StudioResearchSchedule({
  url,
  selected,
  onBusy,
  onCollected,
  disabled,
}: {
  url: string;
  selected: Book | null;
  onBusy: (v: boolean) => void;
  onCollected: () => Promise<void>;
  disabled: boolean;
}) {
  const [status, setStatus] = useState<Status>();
  const [plan, setPlan] = useState<Plan>();
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const request = useRef<{ key: string; id: string } | undefined>(undefined);
  useEffect(() => {
    let stopped = false;
    void api<Status>(url)
      .then((v) => {
        if (!stopped) {
          setStatus(v);
          setPlan(v.plan);
        }
      })
      .catch((e) => {
        if (!stopped) setError(String(e));
      });
    return () => {
      stopped = true;
    };
  }, [url]);
  function change(next: Plan) {
    setPlan(next);
    setConfirmed(false);
    setNotice("");
  }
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
  const dirty = JSON.stringify(plan) !== JSON.stringify(status?.plan);
  return (
    <details>
      <summary>定期收集作品资料</summary>
      <p>
        默认关闭。启用后，本地引擎运行期间按上海时间检查指定书单；重启只补最近一次到期任务。关闭软件期间不会运行。
      </p>
      <p>
        此处配置资料收集，模型分析须另行启用并确认预算。书单与范围随本次任务固定，修改计划用于以后到期的任务；关闭收集开关也会暂停后续自动分析。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy || disabled || !plan}>
        <legend>每周资料收集计划</legend>
        {plan && (
          <>
            <label>
              <input
                type="checkbox"
                checked={plan.enabled}
                onChange={(e) => change({ ...plan, enabled: e.target.checked })}
              />
              启用每周资料收集
            </label>
            <label>
              每周执行日
              <select
                value={plan.weekday}
                onChange={(e) =>
                  change({ ...plan, weekday: Number(e.target.value) })
                }
              >
                {["周一", "周二", "周三", "周四", "周五", "周六", "周日"].map(
                  (v, i) => (
                    <option key={i} value={i}>
                      {v}
                    </option>
                  ),
                )}
              </select>
            </label>
            <label>
              上海时间
              <input
                type="time"
                value={`${String(plan.hour).padStart(2, "0")}:${String(plan.minute).padStart(2, "0")}`}
                onChange={(e) => {
                  if (e.target.value) {
                    const [hour, minute] = e.target.value
                      .split(":")
                      .map(Number);
                    change({ ...plan, hour, minute });
                  }
                }}
              />
            </label>
            <button
              disabled={
                !selected ||
                plan.books.length >= 100 ||
                plan.books.some(
                  (b) =>
                    b.database === selected.database &&
                    b.local_book_id === selected.local_book_id,
                )
              }
              onClick={() =>
                selected &&
                change({ ...plan, books: [...plan.books, selected] })
              }
            >
              将上方所选作品加入定期书单
            </button>
            {!plan.books.length && (
              <p>请先在上方读取书库、选择作品和使用范围，再加入书单。</p>
            )}
            {plan.books.map((book, i) => (
              <div
                className="studio-card"
                key={`${book.database}:${book.local_book_id}`}
              >
                <p>
                  作品 {book.local_book_id} · {book.database}
                </p>
                <p>
                  {book.analysis_allowed ? "允许本地研究" : "仅保存资料"}；
                  {book.remote_processing_allowed
                    ? "允许后续远端处理"
                    : "不允许远端处理"}
                </p>
                <button
                  onClick={() =>
                    change({
                      ...plan,
                      books: plan.books.filter((_, n) => n !== i),
                    })
                  }
                >
                  移出书单第 {i + 1} 本
                </button>
              </div>
            ))}
            {(
              [
                ["max_books", "每次最多作品数", 1, 100],
                ["max_new_chapters", "新增或改稿章节预算", 1, 10000],
                ["max_input_bytes", "来源读取字节预算", 1, 268435456],
                ["max_runtime_seconds", "本次到期任务最长秒数", 30, 86400],
                ["max_retries", "每本书最多重试次数", 0, 3],
              ] as const
            ).map(([key, label, min, max]) => (
              <label key={key}>
                {label}
                <input
                  type="number"
                  min={min}
                  max={max}
                  value={plan[key]}
                  onChange={(e) =>
                    change({ ...plan, [key]: Number(e.target.value) })
                  }
                />
              </label>
            ))}
            <p>
              读取前计入原始段落、目录和文字元数据的字节数；失败重试也占预算。时间预算包含重试等待，超限后本次任务暂停。
            </p>
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              确认定期书单、使用范围、时间和预算
            </label>
            <button
              disabled={!confirmed || !status}
              onClick={() =>
                void act(async () => {
                  if (!status) return;
                  const payload = {
                    expected_revision: status.revision,
                    plan,
                    confirmed,
                  };
                  const key = JSON.stringify(payload);
                  if (request.current?.key !== key)
                    request.current = { key, id: uid() };
                  await api(url, "PUT", {
                    ...payload,
                    request_id: request.current.id,
                  });
                  const next = await api<Status>(url);
                  setStatus(next);
                  setPlan(next.plan);
                  setConfirmed(false);
                  request.current = undefined;
                  setNotice(
                    next.plan.enabled
                      ? "定期收集计划已启用。"
                      : "定期收集计划已关闭。",
                  );
                })
              }
            >
              保存定期收集计划
            </button>
            {dirty && <p>当前修改尚未保存。</p>}
          </>
        )}
        <button
          onClick={() =>
            void act(async () => {
              const next = await api<Status>(url);
              setStatus(next);
              setPlan(next.plan);
              setConfirmed(false);
              await onCollected();
            })
          }
        >
          重新读取计划和进度
        </button>
        <button
          disabled={dirty || !status?.plan.enabled}
          onClick={() =>
            void act(async () => {
              await api(`${url}/check-due`, "POST");
              setStatus(await api<Status>(url));
              await onCollected();
              setNotice(
                "已检查到期任务；未到期、等待重试或已有执行者时不会重复处理。",
              );
            })
          }
        >
          检查到期任务
        </button>
        {status?.runs.map((run) => (
          <details key={run.id}>
            <summary>
              {run.due.slice(0, 10)} · {labels[run.state] ?? run.state}
            </summary>
            <p>
              来源已读 {run.input_bytes} 字节，新增或改稿 {run.new_chapters}{" "}
              章，书数预算外 {run.unselected_books}{" "}
              本；分析进度见下方“定期模型分析”。
            </p>
            {run.reason && <p>{run.reason}</p>}
            {run.items.map((item, i) => (
              <div className="studio-card" key={i}>
                <p>
                  {item.book.local_book_id} · {labels[item.state] ?? item.state}{" "}
                  · 已尝试 {item.attempts} 次
                </p>
                {item.snapshot_id && (
                  <p>
                    已保存原件副本 {item.snapshot_id.slice(0, 8)}；新增或改稿{" "}
                    {item.new_chapters} 章，正文未变 {item.reused_chapters} 章。
                  </p>
                )}
                {item.errors.map((e, j) => (
                  <p key={j}>{e.message}</p>
                ))}
              </div>
            ))}
          </details>
        ))}
      </fieldset>
    </details>
  );
}
