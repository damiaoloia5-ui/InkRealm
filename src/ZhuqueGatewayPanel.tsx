import { saveExportFromLink } from "./localFiles";
import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";

type Connection = {
  configured: boolean;
  id?: string;
  revision: number;
  origin?: string;
  max_calls?: number;
  paused?: boolean;
};
type Job = {
  id: string;
  plan_id: string;
  state: string;
  reason: string;
  endpoint: string;
  submission_hash: string;
  report_hash?: string;
  values?: { ai: number; suspected: number; human: number };
  raw_base64?: string;
};
type Status = {
  connection: Connection;
  calls_used: number;
  pending_global: number;
  jobs: Job[];
};
type Source = {
  document_id: string;
  version_id: string;
  text: string;
  source_hash: string;
};
const names: Record<string, string> = {
  dispatched: "检测中",
  unknown: "结果未知",
  unknown_acknowledged: "已确认未知，不重发",
  received: "报告待归档",
  unverified_report: "原件待核对",
  late_report: "迟到原件，原尝试仍为未知",
  archived: "已归档",
  unverified_archived: "已归档未核对原件",
  failed: "请求失败",
};

export default function ZhuqueGatewayPanel({
  base,
  source,
  onBusy,
  onArchived,
}: {
  base: string;
  source?: Source;
  onBusy: (busy: boolean) => void;
  onArchived: () => Promise<void>;
}) {
  const root = base + "/gateway";
  const [status, setStatus] = useState<Status>();
  const [origin, setOrigin] = useState("");
  const [key, setKey] = useState("");
  const [configRequest, setConfigRequest] = useState(uid);
  const [calls, setCalls] = useState(3);
  const [configConsent, setConfigConsent] = useState("");
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(source ? Array.from(source.text).length : 0);
  const [plan, setPlan] = useState<{ id: string; key: string }>();
  const [sendConsent, setSendConsent] = useState("");
  const [preview, setPreview] = useState<Job>();
  const [archiveConsent, setArchiveConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const requests = useRef(new Map<string, string>());
  const configKey = JSON.stringify({
    origin,
    configRequest,
    calls,
    revision: status?.connection.revision,
  });
  const planKey = JSON.stringify({
    source: source?.source_hash,
    version: source?.version_id,
    start,
    end,
    connection: status?.connection,
  });
  const fixed = plan?.key === planKey ? plan : undefined;
  const characters = source ? Array.from(source.text) : [];
  const validRange =
    Number.isInteger(start) &&
    Number.isInteger(end) &&
    start >= 0 &&
    end > start &&
    end <= characters.length &&
    end - start <= 20000;
  useEffect(() => {
    onBusy(busy);
  }, [busy, onBusy]);
  useEffect(() => () => onBusy(false), [onBusy]);
  useEffect(() => {
    let cancelled = false;
    void api<Status>(root)
      .then((value) => {
        if (!cancelled) {
          setStatus(value);
          setOrigin(value.connection.origin ?? "");
        }
      })
      .catch((e) => {
        if (!cancelled) setError(String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [root]);
  function requestId(value: string) {
    const old = requests.current.get(value);
    if (old) return old;
    const id = uid();
    requests.current.set(value, id);
    return id;
  }
  async function refresh() {
    setStatus(await api<Status>(root));
  }
  async function act(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await work();
      await refresh();
    } catch (e) {
      setError(
        String(e) + "；如响应中断，请刷新调用记录，不要另建计划重复上传。",
      );
    } finally {
      setBusy(false);
    }
  }
  function originalText(job: Job) {
    if (!job.raw_base64) return "";
    return new TextDecoder().decode(
      Uint8Array.from(atob(job.raw_base64), (c) => c.charCodeAt(0)),
    );
  }
  function download(job: Job) {
    if (!job.raw_base64) return;
    const bytes = Uint8Array.from(atob(job.raw_base64), (c) => c.charCodeAt(0));
    const url = URL.createObjectURL(
      new Blob([bytes], { type: "application/json" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = `zhuque-${job.id}.json`;
    void saveExportFromLink(a).catch(() => {});
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
  return (
    <details className="studio-ledger">
      <summary>朱雀官方网关检测</summary>
      <p>
        需要已开通朱雀的腾讯云网关和密钥。以下操作会把你确认的选区上传到该网关，并产生检测费用；网页与
        API 结果分别记录。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <button disabled={busy} onClick={() => void act(refresh)}>
        刷新检测调用记录
      </button>
      <p>
        本轮检测 {status?.calls_used ?? 0} / {status?.connection.max_calls ?? 0}{" "}
        次 · 费用未知 · 未结束或未知 {status?.pending_global ?? 0} 次。
        {status?.connection.paused && "当前连接已暂停，请检查官方账户。"}
      </p>
      <details>
        <summary>配置检测网关</summary>
        <fieldset disabled={busy}>
          <label>
            官方控制台分配的网关地址
            <input
              aria-label="检测网关地址"
              placeholder="https://你的网关域名"
              value={origin}
              maxLength={253}
              onChange={(e) => {
                setOrigin(e.target.value);
                setConfigRequest(uid());
              }}
            />
          </label>
          <label>
            检测网关密钥
            <input
              aria-label="检测网关密钥"
              type="password"
              autoComplete="off"
              value={key}
              maxLength={2048}
              onChange={(e) => {
                setKey(e.target.value);
                setConfigRequest(uid());
              }}
            />
          </label>
          <label>
            本轮检测次数上限
            <input
              aria-label="本轮检测次数上限"
              type="number"
              min={1}
              max={1000}
              value={calls}
              onChange={(e) => {
                setCalls(Number(e.target.value));
                setConfigRequest(uid());
              }}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={configConsent === configKey}
              onChange={(e) =>
                setConfigConsent(e.target.checked ? configKey : "")
              }
            />
            我确认网关来自自己的腾讯云控制台、已开通朱雀服务，并接受独立计费及本轮次数上限。
          </label>
          <button
            disabled={!key || !origin || configConsent !== configKey}
            onClick={() =>
              void act(async () => {
                await api(root + "/connection", "POST", {
                  request_id: configRequest,
                  expected_revision: status?.connection.revision ?? 0,
                  origin,
                  api_key: key,
                  max_calls: calls,
                  confirmed: true,
                });
                setKey("");
                setConfigRequest(uid());
                setConfigConsent("");
                setNotice("检测密钥已加密保存；尚未验证真实服务。");
              })
            }
          >
            保存检测连接与预算
          </button>
          <button
            disabled={!status?.connection.configured}
            onClick={() =>
              void act(async () => {
                await api(root + "/disconnect", "POST", { confirmed: true });
                setNotice("本地检测密钥已清除；远端密钥需在官方控制台处理。");
              })
            }
          >
            清除本地检测密钥
          </button>
        </fieldset>
      </details>
      <fieldset disabled={busy}>
        <legend>固定本次检测</legend>
        <p>
          {source
            ? `所选版本 ${source.version_id.slice(0, 8)} · 全文 ${characters.length} 字符`
            : "请先在下方选择并读取稿件版本。"}
        </p>
        <div className="studio-form-grid">
          <label>
            检测起点
            <input
              aria-label="网关检测起点"
              type="number"
              min={0}
              value={start}
              onChange={(e) => setStart(Number(e.target.value))}
            />
          </label>
          <label>
            检测终点
            <input
              aria-label="网关检测终点"
              type="number"
              min={1}
              value={end}
              onChange={(e) => setEnd(Number(e.target.value))}
            />
          </label>
        </div>
        <p>
          位置从零开始，终点不含；按 Unicode 字符计算。当前连接一次最多处理
          20000 字符，不自动截断或拆分。
        </p>
        {validRange && (
          <pre className="studio-source">
            {characters.slice(start, end).join("")}
          </pre>
        )}
        <button
          disabled={
            !source ||
            !validRange ||
            !status?.connection.configured ||
            status.connection.paused
          }
          onClick={() =>
            void act(async () => {
              const result = await api<{ group_id: string }>(
                root + "/plans",
                "POST",
                {
                  request_id: requestId(planKey),
                  connection_id: status?.connection.id,
                  connection_revision: status?.connection.revision,
                  document_id: source?.document_id,
                  version_id: source?.version_id,
                  start,
                  end,
                  confirmed: true,
                },
              );
              setPlan({ id: result.group_id, key: planKey });
              setSendConsent("");
              setNotice("稿件、范围和网关已固定，尚未上传。");
            })
          }
        >
          固定网关检测计划
        </button>
        <p>目标分别记录 AI 占比与疑似占比；局部结果不会当成整篇或整本结论。</p>
        <label>
          <input
            type="checkbox"
            disabled={!fixed}
            checked={Boolean(fixed && sendConsent === fixed.key)}
            onChange={(e) =>
              setSendConsent(e.target.checked && fixed ? fixed.key : "")
            }
          />
          我确认上传上述固定选区到所选网关，检测费用未知，每个计划只发送一次。
        </label>
        <button
          disabled={
            !fixed ||
            sendConsent !== fixed.key ||
            Boolean(status?.pending_global) ||
            status?.jobs.some((j) => j.plan_id === fixed.id)
          }
          onClick={() =>
            void act(async () => {
              await api(root + "/send", "POST", {
                plan_id: fixed?.id,
                confirmed_upload_and_cost: true,
              });
              setSendConsent("");
              setNotice("调用记录已更新，请预览原始报告。");
            })
          }
        >
          发送一次网关检测
        </button>
      </fieldset>
      <section aria-label="网关检测历史">
        {status?.jobs.map((job) => (
          <article key={job.id}>
            <p>
              <strong>{names[job.state] ?? job.state}</strong> ·{" "}
              {job.id.slice(0, 8)} · {job.reason}
            </p>
            <p>{job.endpoint}</p>
            {job.values && (
              <p>
                AI 占比 {job.values.ai} · 疑似占比 {job.values.suspected} ·
                人工占比 {job.values.human}（原始概率值）
              </p>
            )}
            {job.report_hash && (
              <button
                disabled={busy}
                onClick={() =>
                  void act(async () => {
                    setPreview(await api<Job>(root + "/jobs/" + job.id));
                    setArchiveConsent(false);
                  })
                }
              >
                预览网关原件 {job.id.slice(0, 8)}
              </button>
            )}
            {["dispatched", "unknown"].includes(job.state) && (
              <button
                disabled={busy}
                onClick={() =>
                  void act(async () => {
                    await api(
                      root + "/jobs/" + job.id + "/acknowledge",
                      "POST",
                      { confirmed: true },
                    );
                  })
                }
              >
                确认结果及费用未知，不重发 {job.id.slice(0, 8)}
              </button>
            )}
          </article>
        ))}
      </section>
      {preview && (
        <fieldset disabled={busy}>
          <legend>核对网关原件</legend>
          <p>提交指纹 {preview.submission_hash}</p>
          <p>原件指纹 {preview.report_hash}</p>
          <pre className="studio-source">{originalText(preview)}</pre>
          <button onClick={() => download(preview)}>下载网关响应原件</button>
          {["received", "unverified_report", "late_report"].includes(
            preview.state,
          ) && (
            <>
              <label>
                <input
                  type="checkbox"
                  checked={archiveConsent}
                  onChange={(e) => setArchiveConsent(e.target.checked)}
                />
                我已核对原件、版本和指标含义，确认归档该次结果。
              </label>
              <button
                disabled={!archiveConsent}
                onClick={() =>
                  void act(async () => {
                    await api(
                      root + "/jobs/" + preview.id + "/archive",
                      "POST",
                      { report_hash: preview.report_hash, confirmed: true },
                    );
                    setPreview(undefined);
                    setArchiveConsent(false);
                    await onArchived();
                    setNotice(
                      "原件及尝试结果已归档；正文改变后不会沿用旧结论。",
                    );
                  })
                }
              >
                确认归档网关报告
              </button>
            </>
          )}
        </fieldset>
      )}
    </details>
  );
}
