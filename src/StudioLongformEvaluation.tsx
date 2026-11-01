import { saveExportFromLink } from "./localFiles";
import PlainError from "./PlainError";
import { useEffect, useState } from "react";
import { api } from "./api";
import { studioBase, type StudioState } from "./studio";
import StudioLongformPhases from "./StudioLongformPhases";
import LongformQueryExecution from "./LongformQueryExecution";
import LongformWorkspaces from "./LongformWorkspaces";
import LongformCaseMemory from "./LongformCaseMemory";
import LongformChanges from "./LongformChanges";
import LongformPhaseExecutions from "./LongformPhaseExecutions";

type Plan = {
  request_id: string;
  title: string;
  evidence_kind: string;
  confirmed: boolean;
} & Record<string, unknown>;
type Preview = {
  missing: string[];
  data_requirements_met: boolean;
  sources: Record<
    string,
    { title: string; nonspace_characters: number; chapters: number }
  >;
};
type Study = { id: string; title: string; evidence_kind: string };
type Metrics = {
  planned: number;
  completed: number;
  evidence_recall: number | null;
  answer_correct: number | null;
  unknown_preserved: number | null;
  forbidden_leaks: number;
};
type Report = {
  id: string;
  title: string;
  evidence_kind: string;
  missing: string[];
  totals: Metrics;
  by_category: Record<string, Metrics>;
  status_counts: Record<string, number>;
  costs: {
    calls: number;
    known_input_tokens: number;
    unknown_input_attempts: number;
    elapsed_seconds: number;
    known_cost_minor: number;
    unknown_cost_attempts: number;
  };
  budget_exceeded: boolean;
  boundary: string;
};
const categories: Record<string, string> = {
  explicit_fact: "显式事实",
  event_relation: "跨事件关联",
  story_time: "时间与倒叙",
  character_knowledge: "人物知识与误信",
  alias_identity: "别名与同名",
  unknown_ambiguous: "未知与歧义",
};
const statuses: Record<string, string> = {
  not_run: "未执行",
  completed: "已完成",
  failed: "失败",
  cancelled: "取消",
  budget_skipped: "预算不足",
  unknown: "结果未知",
};
const percent = (v: number | null) =>
  v === null ? "无适用样本" : `${(100 * v).toFixed(1)}%`;
function download(name: string, value: unknown) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(value, null, 2)], {
      type: "application/json;charset=utf-8",
    }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = `${name}.json`;
  void saveExportFromLink(link).catch(() => {});
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function StudioLongformEvaluation({
  state,
  onBusy,
}: {
  state: StudioState;
  onBusy: (v: boolean) => void;
}) {
  const base = `${studioBase(state.project)}/longform-evaluations`;
  const [list, setList] = useState<Study[]>([]);
  const [plan, setPlan] = useState<Plan>();
  const [preview, setPreview] = useState<Preview>();
  const [confirmed, setConfirmed] = useState(false);
  const [report, setReport] = useState<Report>();
  const [reportVersion, setReportVersion] = useState(0);
  const [outcome, setOutcome] = useState<Record<string, unknown>>();
  const [outcomeConfirmed, setOutcomeConfirmed] = useState(false);
  const [queries, setQueries] = useState<{ id: string; question: string }[]>(
    [],
  );
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    let stopped = false;
    void api<Study[]>(base)
      .then((v) => {
        if (!stopped) setList(v);
      })
      .catch((e) => {
        if (!stopped) setError(String(e));
      });
    return () => {
      stopped = true;
    };
  }, [base]);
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
  async function open(id: string) {
    const value = await api<Report>(`${base}/${id}`);
    const labels = await api<{
      request: { queries: { id: string; question: string }[] };
    }>(`${base}/${id}/labels`);
    setReport(value);
    setReportVersion((v) => v + 1);
    setQueries(
      labels.request.queries.map((q) => ({ id: q.id, question: q.question })),
    );
    setQuery("");
    setOutcome(undefined);
    setOutcomeConfirmed(false);
  }
  async function readFile(file: File) {
    if (file.size > 1_800_000)
      throw new Error("验收文件超过 1.8 MB，请检查是否误放入整部正文。");
    const value: unknown = JSON.parse(await file.text());
    if (!value || typeof value !== "object" || Array.isArray(value))
      throw new Error("请选择有效的验收 JSON 文件。");
    return value as Record<string, unknown>;
  }
  return (
    <section className="studio-panel">
      <h2>长篇效果测试</h2>
      <p>
        先固定作品、问题、独立标注、配置和预算，再记录全部结果。原文从“作品资料”取得，答案标注单独保留。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      {report && (
        <LongformWorkspaces
          key={`workspaces:${report.id}`}
          url={`${studioBase(state.project)}/longform-execution/${report.id}/workspaces`}
          onBusy={(value) => {
            setBusy(value);
            onBusy(value);
          }}
        />
      )}
      <LongformQueryExecution
        base={studioBase(state.project)}
        study={report?.id}
        queries={queries}
        onBusy={(value) => {
          setBusy(value);
          onBusy(value);
        }}
      />
      {report && (
        <LongformCaseMemory
          key={`case-memory:${report.id}`}
          url={`${studioBase(state.project)}/longform-execution/${report.id}/case-memory`}
          onBusy={(value) => {
            setBusy(value);
            onBusy(value);
          }}
        />
      )}
      {report && (
        <LongformPhaseExecutions
          key={`phase-executions:${report.id}`}
          base={studioBase(state.project)}
          study={report.id}
          disabled={busy}
        />
      )}
      {report && (
        <LongformChanges
          key={`changes:${report.id}`}
          url={`${studioBase(state.project)}/longform-execution/${report.id}/changes`}
          phaseUrl={`${base}/${report.id}/phases`}
          onBusy={(value) => {
            setBusy(value);
            onBusy(value);
          }}
        />
      )}
      <fieldset disabled={busy}>
        <legend>固定验收计划</legend>
        <label>
          导入长篇效果测试计划
          <input
            type="file"
            accept=".json,application/json"
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              setPlan(undefined);
              setPreview(undefined);
              setConfirmed(false);
              if (file)
                void act(async () => {
                  const value = await readFile(file);
                  const checked = await api<Preview>(
                    `${base}/preview`,
                    "POST",
                    { ...value, confirmed: false },
                  );
                  setPlan({ ...value, confirmed: false } as Plan);
                  setPreview(checked);
                });
            }}
          />
        </label>
        {plan && preview && (
          <>
            <h3>{plan.title}</h3>
            <p>
              {plan.evidence_kind === "controlled_fixture"
                ? "受控测试材料：不能作为真实长稿通过证据。"
                : "自有或授权实稿：固定前须满足全部数据条件。"}
            </p>
            {Object.entries(preview.sources).map(([id, source]) => (
              <p key={id}>
                {source.title}：{source.chapters} 章，
                {source.nonspace_characters} 个非空白字符。
              </p>
            ))}
            {preview.missing.length > 0 ? (
              <ul aria-label="验收缺项">
                {preview.missing.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            ) : (
              <p>数据数量条件已满足；实际模型表现尚未验证。</p>
            )}
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              确认固定配置和标注，所选作品不再用于日常研究调参
            </label>
            <button
              disabled={
                !confirmed ||
                (plan.evidence_kind === "authorized_manuscript" &&
                  !preview.data_requirements_met)
              }
              onClick={() =>
                void act(async () => {
                  const value = await api<{ id: string }>(base, "POST", {
                    ...plan,
                    confirmed,
                  });
                  setList(await api<Study[]>(base));
                  await open(value.id);
                  setNotice("验收计划已固定，尚未执行的查询保留在分母中。");
                })
              }
            >
              固定长篇效果测试计划
            </button>
          </>
        )}
      </fieldset>
      <h3>已有验收计划</h3>
      <button
        disabled={busy}
        onClick={() => void act(async () => setList(await api<Study[]>(base)))}
      >
        刷新验收计划
      </button>
      {list.map((item) => (
        <p key={item.id}>
          <button disabled={busy} onClick={() => void act(() => open(item.id))}>
            {item.title} ·{" "}
            {item.evidence_kind === "controlled_fixture"
              ? "受控测试"
              : "授权实稿"}
          </button>
        </p>
      ))}
      {report && (
        <fieldset disabled={busy}>
          <legend>{report.title} · 结果记录</legend>
          <p role="status">{report.boundary}</p>
          <p>
            固定查询 {report.totals.planned} 项；完成 {report.totals.completed}{" "}
            项。
          </p>
          <p>
            {Object.entries(report.status_counts)
              .map(([key, value]) => `${statuses[key] ?? key} ${value} 项`)
              .join("；")}
          </p>
          <p>
            证据召回 {percent(report.totals.evidence_recall)}；有证据答案正确{" "}
            {percent(report.totals.answer_correct)}；未知处理{" "}
            {percent(report.totals.unknown_preserved)}；禁止泄漏{" "}
            {report.totals.forbidden_leaks} 项。
          </p>
          <details>
            <summary>按问题类别查看</summary>
            {Object.entries(report.by_category).map(([key, value]) => (
              <p key={key}>
                {categories[key]}：{value.completed}/{value.planned}{" "}
                项；证据召回 {percent(value.evidence_recall)}；答案正确{" "}
                {percent(value.answer_correct)}。
              </p>
            ))}
          </details>
          <p>
            查询已登记调用 {report.costs.calls} 次，已知输入{" "}
            {report.costs.known_input_tokens} tokens，输入用量未知{" "}
            {report.costs.unknown_input_attempts} 次；用时{" "}
            {report.costs.elapsed_seconds} 秒；费用未知{" "}
            {report.costs.unknown_cost_attempts} 次。
          </p>
          {report.budget_exceeded && (
            <p role="alert">
              已登记用量超过固定预算；这份记录不能作为预算验收通过。
            </p>
          )}
          <StudioLongformPhases
            key={`${report.id}:${reportVersion}`}
            url={`${base}/${report.id}/phases`}
            onBusy={(v) => {
              setBusy(v);
              onBusy(v);
            }}
          />
          <label>
            验收问题
            <select value={query} onChange={(e) => setQuery(e.target.value)}>
              <option value="">选择固定问题</option>
              {queries.map((q) => (
                <option key={q.id} value={q.id}>
                  {q.question}
                </option>
              ))}
            </select>
          </label>
          <button
            disabled={!query}
            onClick={() =>
              void act(async () =>
                download(
                  "长篇效果测试任务-不含答案",
                  await api(`${base}/${report.id}/tasks/${query}`),
                ),
              )
            }
          >
            导出不含答案的任务
          </button>
          <button
            onClick={() =>
              void act(async () =>
                download(
                  "长篇效果测试-人工标注",
                  await api(`${base}/${report.id}/labels`),
                ),
              )
            }
          >
            导出人工核对标注
          </button>
          <button onClick={() => download("长篇效果测试-结果报告", report)}>
            导出验收报告
          </button>
          <label>
            导入查询核对结果
            <input
              type="file"
              accept=".json,application/json"
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                setOutcome(undefined);
                setOutcomeConfirmed(false);
                if (file)
                  void act(async () => setOutcome(await readFile(file)));
              }}
            />
          </label>
          {outcome && (
            <>
              <label>
                待保存的完整结果
                <textarea
                  readOnly
                  rows={10}
                  value={JSON.stringify(outcome, null, 2)}
                />
              </label>
              <p>
                结果状态：{statuses[String(outcome.status)] ?? "无效"}；问题：
                {queries.find((q) => q.id === outcome.query_id)?.question ??
                  "不属于当前计划"}
              </p>
              <label>
                <input
                  type="checkbox"
                  checked={outcomeConfirmed}
                  onChange={(e) => setOutcomeConfirmed(e.target.checked)}
                />
                确认核对结果和实际用量，不替换已有失败结果
              </label>
              <button
                disabled={!outcomeConfirmed}
                onClick={() =>
                  void act(async () => {
                    await api(`${base}/${report.id}/outcomes`, "POST", {
                      ...outcome,
                      confirmed: true,
                    });
                    await open(report.id);
                    setNotice("核对结果已保存。");
                  })
                }
              >
                保存查询核对结果
              </button>
            </>
          )}
        </fieldset>
      )}
    </section>
  );
}
