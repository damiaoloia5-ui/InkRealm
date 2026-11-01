import { saveExportFromLink } from "./localFiles";
import PlainError from "./PlainError";
import { useEffect, useState } from "react";
import { api } from "./api";
import { phaseNames } from "./LongformPhaseBinding";

type Report = {
  configuration: { hash: string; model: string } | null;
  calls: {
    call_id: string;
    slot: string;
    state: string;
    input_tokens: number | null;
    elapsed_seconds: number;
  }[];
  phases: Record<string, unknown>;
  boundary: string;
};
export default function LongformPhaseExecutions({
  base,
  study,
  disabled,
}: {
  base: string;
  study: string;
  disabled: boolean;
}) {
  const url = `${base}/longform-evaluations/${study}`;
  const [report, setReport] = useState<Report>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  useEffect(() => {
    let closed = false;
    void api<Report>(`${url}/executions`)
      .then((v) => {
        if (!closed) setReport(v);
      })
      .catch((e) => {
        if (!closed) setError(String(e));
      });
    return () => {
      closed = true;
    };
  }, [url]);
  async function act(f: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await f();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <details>
      <summary>首建、重建和试写的实际调用</summary>
      <fieldset disabled={busy || disabled}>
        <p>
          先固定执行配置，再进入独立测试作品的“记忆提取”或“AI
          帮我写”，选择对应阶段。记忆接受、重建发布和正文接受仍由作者检查。
        </p>
        {error && <PlainError error={error} />}
        {!report ? (
          <p>正在读取阶段配置。</p>
        ) : !report.configuration ? (
          <>
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              确认固定当前技能、模型和适配配置，不覆盖已有阶段
            </label>
            <button
              disabled={!confirmed}
              onClick={() =>
                void act(async () => {
                  await api(`${url}/execution-configuration`, "POST", {
                    confirmed: true,
                  });
                  setReport(await api<Report>(`${url}/executions`));
                  setConfirmed(false);
                })
              }
            >
              固定阶段执行配置
            </button>
          </>
        ) : (
          <p>
            阶段配置已固定 · 模型 {report.configuration.model} · 指纹{" "}
            {report.configuration.hash.slice(0, 16)}
          </p>
        )}
        <button
          onClick={() =>
            void act(async () =>
              setReport(await api<Report>(`${url}/executions`)),
            )
          }
        >
          刷新阶段调用
        </button>
        <button
          disabled={!report?.calls.length}
          onClick={() => {
            const blob = new Blob([JSON.stringify(report, null, 2)], {
              type: "application/json",
            });
            const link = document.createElement("a");
            link.href = URL.createObjectURL(blob);
            link.download = `longform-phase-calls-${study}.json`;
            void saveExportFromLink(link).catch(() => {});
            setTimeout(() => URL.revokeObjectURL(link.href), 1000);
          }}
        >
          导出阶段调用与核对字段
        </button>
        {report?.calls.map((call) => (
          <p key={call.call_id}>
            {phaseNames[call.slot.split(":")[0]]} · {call.state} · 输入{" "}
            {call.input_tokens ?? "未知"} · {call.elapsed_seconds} 秒 ·{" "}
            {call.call_id.slice(0, 12)}
          </p>
        ))}
        <p>{report?.boundary}</p>
      </fieldset>
    </details>
  );
}
