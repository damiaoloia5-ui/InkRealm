import { saveExportFromLink } from "./localFiles";
import PlainError from "./PlainError";
import { useEffect, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";
import LongformQuerySelector from "./LongformQuerySelector";

type Run = {
  query_id: string;
  state: string;
  scope_hash: string;
  input_hash: string;
  output: string;
  retrieved: unknown[];
  calls: number;
  input_tokens: number | null;
  actual_cost_minor: number | null;
  elapsed_seconds: number;
  model_call_id: string | null;
};
type Runs = {
  runs: Run[];
  boundary: string;
  budget_accounting: { calls: number; input_reserved: number; seconds: number };
};
type Prepared = {
  scope_hash: string;
  scope: {
    estimated_input: number;
    retrieved: unknown[];
    task: { query: { question: string } };
  };
};
function download(name: string, data: unknown) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = name + ".json";
  void saveExportFromLink(a).catch(() => {});
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export default function LongformQueryExecution({
  base,
  study,
  onBusy,
  queries,
}: {
  base: string;
  study?: string;
  onBusy: (v: boolean) => void;
  queries: { id: string; question: string }[];
}) {
  const [model, setModel] = useState("");
  const [limit, setLimit] = useState(6000);
  const [config, setConfig] = useState<Record<string, unknown>>();
  const [raw, setRaw] = useState("");
  const [prepared, setPrepared] = useState<Prepared>();
  const [confirmed, setConfirmed] = useState(false);
  const [runs, setRuns] = useState<Runs>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const endpoint = `${base}/longform-execution`;
  useEffect(() => {
    let stop = false;
    setRuns(undefined);
    setPrepared(undefined);
    setConfirmed(false);
    setRaw("");
    if (study)
      void api<Runs>(`${endpoint}/${study}`)
        .then((v) => {
          if (!stop) setRuns(v);
        })
        .catch((e) => {
          if (!stop) setError(String(e));
        });
    return () => {
      stop = true;
    };
  }, [endpoint, study]);
  async function act(fn: () => Promise<void>) {
    setBusy(true);
    onBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }
  function changed() {
    setPrepared(undefined);
    setConfirmed(false);
  }
  async function refresh() {
    if (study) setRuns(await api<Runs>(`${endpoint}/${study}`));
  }
  return (
    <details className="studio-panel">
      <summary>运行固定长稿查询</summary>
      <p>
        使用已重建并确认的记忆。程序核对完整已接受章节与固定原稿、查询位置和实际输入；标准答案不会发送。上下文的人物或事物、时间和人物视角仍须独立核对。
      </p>
      {error && <PlainError error={error} />}
      {busy && (
        <p role="status">
          正在处理，请等待；关闭页面后可刷新运行记录，不会自动重发。
        </p>
      )}
      <fieldset disabled={busy}>
        <legend>固定计划前取得配置指纹</legend>
        <label>
          验收模型编号
          <input
            value={model}
            onChange={(e) => {
              setModel(e.target.value);
              setConfig(undefined);
            }}
          />
        </label>
        <label>
          验收输出预算
          <input
            type="number"
            min={1}
            max={100000}
            value={limit}
            onChange={(e) => {
              setLimit(Number(e.target.value));
              setConfig(undefined);
            }}
          />
        </label>
        <button
          disabled={!model}
          onClick={() =>
            void act(async () =>
              setConfig(
                await api(`${endpoint}/configuration`, "POST", {
                  model,
                  output_tokens: limit,
                }),
              ),
            )
          }
        >
          取得查询配置
        </button>
        {config && (
          <>
            <p>
              将下面指纹填入新计划的
              model_configuration_hash；已固定计划不能覆盖修改。
            </p>
            <pre>{String(config.model_configuration_hash)}</pre>
            <button onClick={() => download("长稿查询配置", config)}>
              导出查询配置
            </button>
          </>
        )}
      </fieldset>
      {study && (
        <LongformQuerySelector
          key={study}
          url={`${endpoint}/${study}`}
          queries={queries}
          disabled={busy}
          onChange={() => {
            setRaw("");
            changed();
          }}
          onBusy={(value) => {
            setBusy(value);
            onBusy(value);
          }}
          onPrepare={(value) => {
            setRaw(JSON.stringify(value.request, null, 2));
            setPrepared(value);
            setConfirmed(false);
          }}
        />
      )}
      {study && (
        <fieldset disabled={busy}>
          <legend>准备并单次运行</legend>
          <details>
            <summary>高级：导入或检查查询上下文</summary>
            <p>
              粘贴查询上下文 JSON：query_id、memory_project_id、context。context
              使用“记忆”页的上下文格式；scene.goal 必须为原问题，actions
              为空，不允许提示答案或手选证据。
            </p>
            <label>
              导入验收查询上下文
              <input
                type="file"
                accept=".json,application/json"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  changed();
                  if (file)
                    void act(async () => {
                      if (file.size > 1800000)
                        throw new Error("上下文文件超过 1.8 MB。");
                      const text = await file.text();
                      const value: unknown = JSON.parse(text);
                      if (
                        !value ||
                        typeof value !== "object" ||
                        Array.isArray(value)
                      )
                        throw new Error("请选择上下文对象。");
                      setRaw(text);
                    });
                }}
              />
            </label>
            <label>
              验收查询上下文
              <textarea
                rows={8}
                value={raw}
                onChange={(e) => {
                  setRaw(e.target.value);
                  changed();
                }}
              />
            </label>
            <button
              disabled={!raw.trim()}
              onClick={() =>
                void act(async () => {
                  changed();
                  setPrepared(
                    await api<Prepared>(
                      `${endpoint}/${study}/prepare`,
                      "POST",
                      JSON.parse(raw),
                    ),
                  );
                })
              }
            >
              准备长稿查询
            </button>
          </details>
          {prepared && (
            <>
              <p>
                {prepared.scope.task.query.question}；完整输入估算{" "}
                {prepared.scope.estimated_input}，来源证据{" "}
                {prepared.scope.retrieved.length} 项。
              </p>
              <label>
                <input
                  type="checkbox"
                  checked={confirmed}
                  onChange={(e) => setConfirmed(e.target.checked)}
                />
                确认发送所示固定上下文，并使用当前连接额度
              </label>
              <button
                disabled={!confirmed}
                onClick={() =>
                  void act(async () => {
                    try {
                      await api(`${endpoint}/${study}/execute`, "POST", {
                        ...JSON.parse(raw),
                        scope_hash: prepared.scope_hash,
                        confirmed,
                      });
                    } finally {
                      setConfirmed(false);
                      await refresh();
                    }
                  })
                }
              >
                执行这次查询
              </button>
            </>
          )}
          <button onClick={() => void act(refresh)}>刷新长稿运行记录</button>
        </fieldset>
      )}
      {runs && (
        <>
          <p>
            已占用 {runs.budget_accounting.calls} 次；输入保守计数{" "}
            {runs.budget_accounting.input_reserved}；已计时{" "}
            {runs.budget_accounting.seconds} 秒。
          </p>
          <p>{runs.boundary}</p>
          {runs.runs.map((run) => (
            <article key={run.query_id}>
              <h4>查询 {run.query_id}</h4>
              <p>
                状态：
                {(
                  {
                    running: "执行中",
                    completed: "已收到完整回答",
                    failed: "失败",
                    stale: "来源已变化",
                    cancelled: "未派发取消",
                    unknown: "结果未知",
                    unknown_acknowledged: "已确认未知",
                  } as Record<string, string>
                )[run.state] ?? run.state}
                ；调用记录：{run.model_call_id ?? "尚未取得"}
              </p>
              <label>
                查询原始回答
                <textarea readOnly rows={5} value={run.output} />
              </label>
              <button
                disabled={busy}
                onClick={() => download("长稿查询运行记录", run)}
              >
                导出完整运行记录
              </button>
              {run.state !== "running" && (
                <button
                  disabled={busy}
                  onClick={() =>
                    download("长稿查询待人工核对", {
                      request_id: uid(),
                      query_id: run.query_id,
                      status:
                        run.state === "completed"
                          ? "completed"
                          : run.state === "cancelled"
                            ? "cancelled"
                            : run.state.includes("unknown")
                              ? "unknown"
                              : "failed",
                      ...Object.fromEntries(
                        [
                          "input_hash",
                          "output",
                          "retrieved",
                          "calls",
                          "input_tokens",
                          "actual_cost_minor",
                          "elapsed_seconds",
                        ].map((k) => [k, run[k as keyof Run]]),
                      ),
                      answer_correct: false,
                      uncertainty_preserved: false,
                      forbidden_leak: false,
                      reviewer: "请填写独立核对者",
                      note: "请核对答案、证据和泄漏；默认未判正确。",
                      confirmed: false,
                    })
                  }
                >
                  导出待人工核对结果
                </button>
              )}
              {["running", "unknown"].includes(run.state) && (
                <button
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      await api(`${endpoint}/${study}/acknowledge`, "POST", {
                        query_id: run.query_id,
                        confirmed: true,
                      });
                      await refresh();
                    })
                  }
                >
                  确认中断可能已计费，保留未知且不重发
                </button>
              )}
            </article>
          ))}
        </>
      )}
    </details>
  );
}
