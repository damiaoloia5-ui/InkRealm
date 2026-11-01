import { useEffect, useState } from "react";
import StudioAuxiliaryPanel from "./StudioAuxiliaryPanel";
import StudioMemoryImpact from "./StudioMemoryImpact";
import StudioMemoryExplorer from "./StudioMemoryExplorer";
import StudioForeshadowing from "./StudioForeshadowing";
import {
  command,
  studioBase,
  uid,
  type Chapter,
  type StudioState,
} from "./studio";

type Review = {
  scope: {
    start: number;
    end: number;
    chapter_id: string;
    version_id: string;
    text_hash: string;
  };
  text: string;
};
type Report = {
  coverage_complete: boolean;
  chapters: { title: string; reviewed: boolean; gaps: number[][] }[];
  source_findings: unknown[];
  author_issues: unknown[];
};
type Replay = {
  publishable: boolean;
  replay_hash: string;
  issues: unknown[];
  source_findings: unknown[];
  author_issues: unknown[];
};
export default function StudioMemoryPanel({
  state,
  chapter,
  onBusy,
  onChanged,
  initialFocus,
}: {
  state: StudioState;
  chapter?: Chapter;
  onBusy: (value: boolean) => void;
  onChanged: () => Promise<void>;
  initialFocus?: { id: string; name: string; entity_type: string };
}) {
  const base = studioBase(state.project);
  const [busy, setBusy] = useState(false);
  const [auxiliaryBusy, setAuxiliaryBusy] = useState(false);
  const [impactBusy, setImpactBusy] = useState(false);
  const [explorerBusy, setExplorerBusy] = useState(false);
  const [foreshadowingBusy, setForeshadowingBusy] = useState(false);
  useEffect(
    () =>
      onBusy(
        busy ||
          auxiliaryBusy ||
          impactBusy ||
          explorerBusy ||
          foreshadowingBusy,
      ),
    [busy, auxiliaryBusy, impactBusy, explorerBusy, foreshadowingBusy, onBusy],
  );
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(1000);
  const [review, setReview] = useState<Review>();
  const [report, setReport] = useState<Report>();
  const [replay, setReplay] = useState<Replay>();
  const [confirmed, setConfirmed] = useState(false);
  const [note, setNote] = useState("");
  const [memoryReview, setMemoryReview] = useState("checked");
  const [entityName, setEntityName] = useState("");
  const [entityType, setEntityType] = useState("character");
  const [records, setRecords] = useState("[]");
  const [deltaConfirmed, setDeltaConfirmed] = useState(false);
  const [supersedes, setSupersedes] = useState("");
  const [withdrawIds, setWithdrawIds] = useState("");
  const [withdrawal, setWithdrawal] = useState<{
    preview_hash: string;
    roots: string[];
    [key: string]: unknown;
  }>();
  async function act(task: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await task();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  const epoch = state.readiness.epoch;
  return (
    <div className="studio-panel">
      <h2>故事仍记得什么</h2>
      <StudioForeshadowing
        key={state.project.id}
        state={state}
        onBusy={setForeshadowingBusy}
      />
      <StudioMemoryExplorer
        initialFocus={initialFocus}
        state={state}
        chapter={chapter}
        onBusy={setExplorerBusy}
      />
      <StudioMemoryImpact state={state} onBusy={setImpactBusy} />
      <StudioAuxiliaryPanel
        kind="memory"
        state={state}
        chapter={chapter}
        onBusy={setAuxiliaryBusy}
        onChanged={onChanged}
      />
      <p>
        记忆状态：{state.readiness.status} · 第 {epoch}{" "}
        次更新。正文与记忆分别保存；需要完成来源审查后发布。
      </p>
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy}>
        <legend>登记人物与事物</legend>
        <div className="studio-form-grid">
          <label>
            名称
            <input
              value={entityName}
              onChange={(e) => setEntityName(e.target.value)}
              maxLength={4000}
            />
          </label>
          <label>
            类型
            <select
              value={entityType}
              onChange={(e) => setEntityType(e.target.value)}
            >
              <option value="character">人物</option>
              <option value="object">道具</option>
              <option value="place">地点</option>
              <option value="organization">组织</option>
              <option value="event">事件</option>
              <option value="other">其他</option>
            </select>
          </label>
          <button
            disabled={!entityName.trim()}
            onClick={() =>
              void act(async () => {
                await command(`${base}/memory/delta`, {
                  request: {
                    schema_version: "0.1.0",
                    request_id: uid(),
                    base_revision: state.memory.base_revision,
                    expected_memory_revision: state.memory.memory_revision,
                    records: [
                      {
                        id: uid(),
                        kind: "entity",
                        entity_type: entityType,
                        name: entityName,
                      },
                    ],
                  },
                  author_confirmed: true,
                });
                setEntityName("");
                setReplay(undefined);
                await onChanged();
                setNotice("实体已登记；尚未替它添加任何事实或人物所知。");
              })
            }
          >
            确认登记实体
          </button>
        </div>
        <details>
          <summary>结构化事实、事件与人物认知差量</summary>
          <p>
            用于审查已有提取结果或手动录入。每项来源必须指向已接受章节，模型推断保持
            proposed。
          </p>
          <label>
            记忆记录数组
            <textarea
              value={records}
              onChange={(e) => setRecords(e.target.value)}
              rows={10}
              spellCheck={false}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={deltaConfirmed}
              onChange={(e) => setDeltaConfirmed(e.target.checked)}
            />
            我已核对每条来源、人物所知与时间范围
          </label>
          <button
            disabled={!deltaConfirmed}
            onClick={() =>
              void act(async () => {
                await command(`${base}/memory/delta`, {
                  request: {
                    schema_version: "0.1.0",
                    request_id: uid(),
                    base_revision: state.memory.base_revision,
                    expected_memory_revision: state.memory.memory_revision,
                    records: JSON.parse(records),
                  },
                  author_confirmed: true,
                });
                setDeltaConfirmed(false);
                setReplay(undefined);
                await onChanged();
                setNotice("所选记忆差量已提交，需重新审查当前水位。");
              })
            }
          >
            提交已确认差量
          </button>
        </details>
      </fieldset>
      <fieldset disabled={busy || !epoch}>
        <legend>回读已接受章节</legend>
        <p>
          当前章节：{chapter?.title ?? "请从左侧选择"}。位置以 Unicode
          字符计数，单次最多 30,000 字符。
        </p>
        <div className="studio-form-grid">
          <label>
            开始位置
            <input
              type="number"
              min={0}
              value={start}
              onChange={(e) => setStart(Number(e.target.value))}
            />
          </label>
          <label>
            结束位置
            <input
              type="number"
              min={0}
              value={end}
              onChange={(e) => setEnd(Number(e.target.value))}
            />
          </label>
        </div>
        <button
          disabled={!chapter}
          onClick={() =>
            void act(async () => {
              const prepared = await command<Review>(
                `${base}/memory/review-prepare`,
                {
                  epoch,
                  chapter_id: chapter?.id,
                  start,
                  end,
                },
              );
              const history = await command<
                {
                  request: {
                    request_id: string;
                    supersedes: string | null;
                    scope: Review["scope"];
                  };
                }[]
              >(`${base}/memory/review-history`, { epoch });
              const replaced = new Set(
                history.map((item) => item.request.supersedes),
              );
              const latest = [...history]
                .reverse()
                .find(
                  ({ request }) =>
                    !replaced.has(request.request_id) &&
                    request.scope.chapter_id === prepared.scope.chapter_id &&
                    request.scope.version_id === prepared.scope.version_id &&
                    request.scope.start === prepared.scope.start &&
                    request.scope.end === prepared.scope.end,
                );
              setReview(prepared);
              setSupersedes(latest?.request.request_id ?? "");
              setConfirmed(false);
              setReplay(undefined);
            })
          }
        >
          读取固定选区
        </button>
        {review && (
          <>
            <pre className="studio-source">{review.text}</pre>
            <label>
              记忆检查
              <select
                value={memoryReview}
                onChange={(e) => setMemoryReview(e.target.value)}
              >
                <option value="checked">已核对相关记忆</option>
                <option value="no_relevant_memory">此段没有相关记忆</option>
              </select>
            </label>
            <label>
              回读与处置记录
              <textarea
                value={note}
                onChange={(e) => setNote(e.target.value)}
                maxLength={4000}
              />
            </label>
            <label>
              替代旧审查回执（首次留空）
              <input
                value={supersedes}
                onChange={(e) => setSupersedes(e.target.value)}
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              我已核对该选区的记忆与连续性，当前没有未解决问题
            </label>
            <button
              disabled={!confirmed || !note.trim()}
              onClick={() =>
                void act(async () => {
                  const receipt = await command<{
                    request: { request_id: string };
                  }>(`${base}/memory/review-submit`, {
                    request: {
                      request_id: uid(),
                      scope: review.scope,
                      supersedes: supersedes || null,
                      memory_review: memoryReview,
                      continuity_review: "checked",
                      note,
                      unresolved: [],
                      resolution_note: supersedes ? note : null,
                    },
                    author_confirmed: true,
                  });
                  setSupersedes(receipt.request.request_id);
                  setConfirmed(false);
                  await onChanged();
                  setNotice("审查回执已保存；完整覆盖和事件重放仍需检查。");
                })
              }
            >
              确认选区审查
            </button>
          </>
        )}
      </fieldset>
      <div className="studio-toolbar">
        <button
          disabled={busy || !epoch}
          onClick={() =>
            void act(async () =>
              setReport(
                await command<Report>(`${base}/memory/review-report`, {
                  epoch,
                }),
              ),
            )
          }
        >
          检查审查覆盖
        </button>
        <button
          disabled={busy || !epoch}
          onClick={() =>
            void act(async () => {
              setReplay(
                await command<Replay>(`${base}/memory/replay`, { epoch }),
              );
              setConfirmed(false);
            })
          }
        >
          重放结构化事件
        </button>
      </div>
      {report && (
        <div className="studio-review">
          <h3>
            {report.coverage_complete
              ? "选区覆盖完整"
              : "还有未覆盖的章节或选区"}
          </h3>
          {report.chapters.map((c, i) => (
            <p key={i}>
              {c.title} · {c.reviewed ? "已覆盖" : "待回读"}{" "}
              {JSON.stringify(c.gaps)}
            </p>
          ))}
          <pre>
            {JSON.stringify(
              {
                来源问题: report.source_findings,
                作者问题: report.author_issues,
              },
              null,
              2,
            )}
          </pre>
        </div>
      )}
      {replay && (
        <div className="studio-review">
          <h3>
            {replay.publishable ? "结构检查允许作者发布" : "还有阻断问题"}
          </h3>
          <pre>
            {JSON.stringify(
              {
                事件: replay.issues,
                来源: replay.source_findings,
                审查: replay.author_issues,
              },
              null,
              2,
            )}
          </pre>
          <label>
            发布说明
            <input
              value={note}
              onChange={(e) => setNote(e.target.value)}
              maxLength={4000}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            确认当前审查和重放结果，发布这一记忆水位
          </label>
          <button
            disabled={busy || !replay.publishable || !confirmed || !note.trim()}
            onClick={() =>
              void act(async () => {
                await command(`${base}/memory/publish`, {
                  request: {
                    request_id: uid(),
                    epoch,
                    replay_hash: replay.replay_hash,
                    author_note: note,
                  },
                  author_confirmed: true,
                });
                await onChanged();
                setReplay(undefined);
                setConfirmed(false);
                setNotice("当前记忆水位已发布。");
              })
            }
          >
            发布记忆水位
          </button>
        </div>
      )}
      <details>
        <summary>撤回错误记忆与恢复待办</summary>
        <label>
          撤回的记忆 ID（每行一个）
          <textarea
            value={withdrawIds}
            onChange={(e) => {
              setWithdrawIds(e.target.value);
              setWithdrawal(undefined);
            }}
          />
        </label>
        <button
          disabled={busy || !withdrawIds.trim()}
          onClick={() =>
            void act(async () => {
              setWithdrawal(
                await command(`${base}/memory/withdraw-preview`, {
                  roots: withdrawIds.trim().split(/\s+/),
                }),
              );
              setConfirmed(false);
            })
          }
        >
          预览依赖影响
        </button>
        {withdrawal && (
          <>
            <pre>{JSON.stringify(withdrawal, null, 2)}</pre>
            <label>
              撤回原因
              <input value={note} onChange={(e) => setNote(e.target.value)} />
            </label>
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              确认预览中的全部依赖影响
            </label>
            <button
              disabled={busy || !confirmed || !note.trim()}
              onClick={() =>
                void act(async () => {
                  await command(`${base}/memory/withdraw`, {
                    request: {
                      request_id: uid(),
                      epoch,
                      base_revision: state.memory.base_revision,
                      expected_memory_revision: state.memory.memory_revision,
                      roots: withdrawIds.trim().split(/\s+/),
                      preview_hash: withdrawal.preview_hash,
                      reason: note,
                    },
                    author_confirmed: true,
                  });
                  setWithdrawal(undefined);
                  setReplay(undefined);
                  await onChanged();
                })
              }
            >
              确认撤回错误记忆
            </button>
          </>
        )}
        {state.jobs
          .filter((j) => j.epoch === epoch)
          .map((job) => (
            <div key={job.epoch}>
              <p>待办：{job.status}</p>
              {["rebuilding", "paused_budget", "needs_input"].map((status) => (
                <button
                  key={status}
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      await command(`${base}/memory/checkpoint`, {
                        epoch,
                        expected_seq: job.checkpoint_seq,
                        status,
                        checkpoint: { note: note || "作者调整待办状态" },
                      });
                      await onChanged();
                    })
                  }
                >
                  {
                    {
                      rebuilding: "恢复审查",
                      paused_budget: "按预算暂停",
                      needs_input: "等待资料",
                    }[status]
                  }
                </button>
              ))}
            </div>
          ))}
      </details>
    </div>
  );
}
