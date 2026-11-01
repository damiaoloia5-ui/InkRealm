import { saveExportFromLink } from "./localFiles";
import PlainError from "./PlainError";
import { useEffect, useState } from "react";
import { api } from "./api";

const names: Record<string, string> = {
  initial_build: "首建记忆",
  impact: "改稿影响",
  rebuild: "记忆重建",
  generation: "有界生成",
  continuous: "连续试写",
  query: "查询",
};
const states: Record<string, string> = {
  not_run: "未记录",
  completed: "完成",
  failed: "失败",
  cancelled: "取消",
  budget_skipped: "预算不足",
  unknown: "结果未知",
};
type Cost = {
  calls: number;
  known_input_tokens: number;
  unknown_input_attempts: number;
  elapsed_seconds: number;
  known_cost_minor: number;
  unknown_cost_attempts: number;
};
type Phases = {
  recorded: number;
  planned: number;
  boundary: string;
  budget_exceeded: boolean;
  original_changed_or_unproven: number;
  old_epoch_releases: number;
  critical_violations: number;
  costs: Cost;
  by_phase_costs: Record<string, Cost>;
  frozen_thresholds: Record<string, unknown> | null;
  phases: {
    phase: string;
    case_id: string;
    status: string;
    declared_source_preserved: boolean | null;
    dirty_gate_observed: boolean;
    old_epoch_released: boolean;
    critical_violations: string[];
    residual_issues: string[];
    impact: {
      recall: number;
      false_positive: number;
      unlabelled_selected: number;
    } | null;
  }[];
};
export default function StudioLongformPhases({
  url,
  onBusy,
}: {
  url: string;
  onBusy: (value: boolean) => void;
}) {
  const [report, setReport] = useState<Phases>();
  const [record, setRecord] = useState<Record<string, unknown>>();
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    let stopped = false;
    void api<Phases>(url)
      .then((v) => {
        if (!stopped) setReport(v);
      })
      .catch((e) => {
        if (!stopped) setError(String(e));
      });
    return () => {
      stopped = true;
    };
  }, [url]);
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
  return (
    <details>
      <summary>改稿、生成与全部阶段用量</summary>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy}>
        <legend>长稿阶段记录</legend>
        {report && (
          <>
            <p>{report.boundary}</p>
            <p>
              已记录阶段 {report.recorded}/{report.planned}。
            </p>
            <p>
              全部已登记调用 {report.costs.calls} 次；输入用量未知{" "}
              {report.costs.unknown_input_attempts} 次；费用未知{" "}
              {report.costs.unknown_cost_attempts} 次。
            </p>
            {report.budget_exceeded && (
              <p role="alert">
                全部阶段合计超过固定预算，不能计为预算验收通过。
              </p>
            )}
            <p>
              原稿变化或保护记录待补 {report.original_changed_or_unproven}{" "}
              项；旧任务错误发布 {report.old_epoch_releases} 项；关键生成违规{" "}
              {report.critical_violations} 项。
            </p>
            {!report.frozen_thresholds && (
              <p>这份旧计划未保存指标门槛原件副本，不能补盖为事前固定。</p>
            )}
            {Object.entries(report.by_phase_costs).map(([phase, cost]) => (
              <p key={phase}>
                {names[phase]}：调用 {cost.calls} 次，已知输入{" "}
                {cost.known_input_tokens} tokens，用时 {cost.elapsed_seconds}{" "}
                秒，费用未知 {cost.unknown_cost_attempts} 次。
              </p>
            ))}
            {report.phases.map((row) => (
              <details key={`${row.phase}:${row.case_id}`}>
                <summary>
                  {names[row.phase]} · {states[row.status]} ·{" "}
                  {row.case_id.slice(0, 8)}
                </summary>
                {row.impact && (
                  <p>
                    受影响项召回 {(row.impact.recall * 100).toFixed(1)}
                    %；对照误报 {(row.impact.false_positive * 100).toFixed(1)}
                    %；另有 {row.impact.unlabelled_selected} 项未预标。
                  </p>
                )}
                {(row.phase === "impact" || row.phase === "rebuild") && (
                  <p>
                    声明的原稿指纹：
                    {row.declared_source_preserved === null
                      ? "未登记"
                      : row.declared_source_preserved
                        ? "匹配"
                        : "不匹配"}
                    ；已观察失效门禁：{row.dirty_gate_observed ? "是" : "否"}。
                  </p>
                )}
                {row.critical_violations.map((value, i) => (
                  <p key={`critical-${i}`}>关键违规：{value}</p>
                ))}
                {row.residual_issues.map((value, i) => (
                  <p key={`residual-${i}`}>其他问题：{value}</p>
                ))}
              </details>
            ))}
            <button
              onClick={() => {
                const file = URL.createObjectURL(
                  new Blob([JSON.stringify(report, null, 2)], {
                    type: "application/json;charset=utf-8",
                  }),
                );
                const link = document.createElement("a");
                link.href = file;
                link.download = "长篇效果测试-全部阶段.json";
                void saveExportFromLink(link).catch(() => {});
                setTimeout(() => URL.revokeObjectURL(file), 1000);
              }}
            >
              导出全部阶段报告
            </button>
          </>
        )}
        <label>
          导入阶段核对记录
          <input
            type="file"
            accept=".json,application/json"
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              setRecord(undefined);
              setConfirmed(false);
              if (file)
                void act(async () => {
                  if (file.size > 1_800_000)
                    throw new Error("阶段记录超过 1.8 MB。");
                  const value: unknown = JSON.parse(await file.text());
                  if (
                    !value ||
                    typeof value !== "object" ||
                    Array.isArray(value)
                  )
                    throw new Error("请选择有效的阶段记录 JSON 文件。");
                  setRecord(value as Record<string, unknown>);
                });
            }}
          />
        </label>
        {record && (
          <>
            <label>
              待保存的阶段记录
              <textarea
                readOnly
                rows={12}
                value={JSON.stringify(record, null, 2)}
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              确认保留实际产物、异常和全部失败重试用量
            </label>
            <button
              disabled={!confirmed}
              onClick={() =>
                void act(async () => {
                  await api(url, "POST", { ...record, confirmed });
                  setReport(await api<Phases>(url));
                  setRecord(undefined);
                  setConfirmed(false);
                  setNotice("阶段记录已保存，异常也保留在报告中。");
                })
              }
            >
              保存阶段核对记录
            </button>
          </>
        )}
      </fieldset>
    </details>
  );
}
