import { useEffect, useState } from "react";
import { api } from "./api";
import { useWorksheet } from "./authorTools";
import { studioBase, uid, type StudioState } from "./studio";
import PlainError from "./PlainError";

type Request = {
  request_id: string;
  connection_id: string;
  revision: number;
  model: string;
  prompt: string;
  confirmed: true;
};
type Sheet = { prompt: string; model: string; request?: Request };
type Job = {
  request_id: string;
  call_id: string;
  state: string;
  model: string;
  created_at: number;
  asset_id: string | null;
  message: string;
};
type Status = {
  connection: {
    models: string[];
    connection_id?: string;
    revision?: number;
    name?: string;
    message: string;
    budget?: { configured: boolean; paused?: boolean };
  };
  history: Job[];
};
const empty: Sheet = { prompt: "", model: "" };
export default function StudioImageGenerator({
  state,
  onBusy,
  onUse,
  disabled,
}: {
  state: StudioState;
  onBusy: (value: boolean) => void;
  onUse: (id: string) => void;
  disabled: boolean;
}) {
  const base = studioBase(state.project);
  const [sheetBusy, setSheetBusy] = useState(false);
  const sheet = useWorksheet<Sheet>(base, "image-design", empty, setSheetBusy);
  const [status, setStatus] = useState<Status>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [preview, setPreview] = useState<{ id: string; uri: string }>();
  useEffect(() => {
    onBusy(sheetBusy || busy);
    return () => onBusy(false);
  }, [sheetBusy, busy, onBusy]);
  useEffect(() => {
    const controller = new AbortController();
    void api<Status>(`${base}/image-generation`, "GET", undefined, {
      signal: controller.signal,
    })
      .then((value) => {
        if (!controller.signal.aborted) setStatus(value);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(String(e));
      });
    return () => controller.abort();
  }, [base]);
  async function refresh() {
    setBusy(true);
    setError("");
    try {
      setStatus(await api<Status>(`${base}/image-generation`));
    } catch (e) {
      setStatus(undefined);
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function generate() {
    if (
      !confirmed ||
      !status?.connection.connection_id ||
      !status.connection.revision
    )
      return;
    setBusy(true);
    setError("");
    try {
      const request = sheet.value.request ?? {
        request_id: uid(),
        connection_id: status.connection.connection_id,
        revision: status.connection.revision,
        model: sheet.value.model || status.connection.models[0],
        prompt: sheet.value.prompt,
        confirmed: true as const,
      };
      if (!sheet.value.request) sheet.change({ ...sheet.value, request });
      if (!(await sheet.save())) return;
      await api<Job>(`${base}/image-generation`, "POST", request, {
        timeoutMs: 210000,
      });
      setStatus(await api<Status>(`${base}/image-generation`));
      setConfirmed(false);
    } catch (e) {
      setStatus(undefined);
      setError(`${String(e)} 请先刷新结果；同一请求不会再次发送给绘图服务。`);
    } finally {
      setBusy(false);
    }
  }
  async function view(job: Job) {
    if (!job.asset_id) return;
    setBusy(true);
    setError("");
    try {
      const file = await api<{ mime: string; content: string }>(
        `/storage/exports/${job.asset_id}`,
      );
      if (!["image/png", "image/jpeg"].includes(file.mime))
        throw new Error("图片格式不受支持。");
      setPreview({
        id: job.asset_id,
        uri: `data:${file.mime};base64,${file.content}`,
      });
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  const pending = status?.history.some((job) =>
    ["reserved", "dispatched", "outcome_unknown"].includes(job.state),
  );
  const current = status?.history.find(
    (job) => job.request_id === sheet.value.request?.request_id,
  );
  return (
    <details className="author-image-generator" {...sheet.handlers}>
      <summary>用 AI 画封面背景</summary>
      <p>{status?.connection.message ?? "正在读取绘图连接…"}</p>
      {(error || sheet.error) && <PlainError error={error || sheet.error} />}
      {sheet.error && (
        <button
          disabled={busy || sheet.saving}
          onClick={() => void sheet.reload()}
        >
          重新读取绘图草稿（放弃未保存修改）
        </button>
      )}
      <fieldset disabled={disabled || busy || sheet.saving || !sheet.loaded}>
        <legend>本次发送内容</legend>
        <p>
          账户：{status?.connection.name || "尚未选择"}
          。仅发送下方画面描述；正文不会随请求上传。
        </p>
        <label>
          绘图模型
          <select
            disabled={!!sheet.value.request}
            value={sheet.value.model || status?.connection.models[0] || ""}
            onChange={(e) => {
              sheet.change({ ...sheet.value, model: e.target.value });
              setConfirmed(false);
            }}
          >
            <option value="" disabled>
              选择绘图模型
            </option>
            {status?.connection.models.map((model) => (
              <option key={model}>{model}</option>
            ))}
          </select>
        </label>
        <label>
          想画什么
          <textarea
            disabled={!!sheet.value.request}
            rows={4}
            maxLength={2000}
            value={sheet.value.prompt}
            onChange={(e) => {
              sheet.change({ ...sheet.value, prompt: e.target.value });
              setConfirmed(false);
            }}
            placeholder="例如：夜色中的海边灯塔，远处有微弱船灯，上方留出书名位置，不写文字。"
          />
        </label>
        <button disabled={!sheet.dirty} onClick={() => void sheet.save()}>
          保存绘图草稿
        </button>
        <label>
          <input
            type="checkbox"
            checked={confirmed}
            onChange={(e) => setConfirmed(e.target.checked)}
          />
          我同意发送上述描述，使用当前 API
          账户生成一张图片；图片输出另计费，以服务商账单为准。
        </label>
        <div className="author-actions">
          <button
            disabled={
              !confirmed ||
              !sheet.value.prompt.trim() ||
              !status?.connection.models.length ||
              !status.connection.budget?.configured ||
              status.connection.budget?.paused ||
              !!current
            }
            onClick={() => void generate()}
          >
            {sheet.value.request ? "确认同一请求结果" : "确认并生成一张"}
          </button>
          <button onClick={() => void refresh()}>刷新绘图结果</button>
          {sheet.value.request && (
            <button
              disabled={!status || pending}
              onClick={() => {
                sheet.change({
                  prompt: sheet.value.prompt,
                  model: sheet.value.model,
                });
                setConfirmed(false);
              }}
            >
              开始新的绘图
            </button>
          )}
        </div>
        {!status?.connection.budget?.configured && (
          <p>请先在 AI 连接中设置本地调用预算。</p>
        )}
        {pending && (
          <p>
            存在正在进行或结果未知的请求。请先刷新；若已中断，请在 AI
            连接中核对并确认中断记录。
          </p>
        )}
        {status?.history.map((job) => (
          <div className="author-card" key={job.call_id}>
            <p>
              {new Date(job.created_at * 1000).toLocaleString()} · {job.model}
            </p>
            <p>{job.message}</p>
            {job.asset_id && (
              <button onClick={() => void view(job)}>预览这张图片</button>
            )}
          </div>
        ))}
        {preview && (
          <div>
            <img
              className="author-art"
              src={preview.uri}
              alt="生成的封面背景预览"
            />
            <button onClick={() => onUse(preview.id)}>用作当前封面背景</button>
          </div>
        )}
      </fieldset>
    </details>
  );
}
