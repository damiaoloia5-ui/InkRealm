import { saveExportFromLink } from "./localFiles";
import PlainError from "./PlainError";
import { useEffect, useState } from "react";
import { api } from "./api";
import { hash, studioBase, uid, type StudioState } from "./studio";
import DetectionLedger, { type DetectionPlan } from "./DetectionLedger";
import ZhuqueGatewayPanel from "./ZhuqueGatewayPanel";
import DetectionComparisonView, {
  type Comparison,
} from "./DetectionComparisonView";

type Source = {
  document_id: string;
  version_id: string;
  title: string;
  kind: string;
};
type SourceText = {
  text: string;
  source_hash: string;
  current_version_id: string | null;
};
type Result = {
  status: string;
  goal_result: string;
  reason: string;
  coverage?: number;
  field_value?: unknown;
  metric?: string;
  goal?: string;
};
type Record = {
  id: string;
  created_at: string;
  document_id: string | null;
  version_id: string | null;
  report_hash: string;
  current_result: Result;
  payload: {
    filename: string;
    note: string;
    format: string;
    preview: Result;
    mapping: {
      provider: string;
      endpoint: string;
      provider_version: string;
      field_path: string[];
    } | null;
    reviewer: string;
    transcription_reviewed: boolean;
  };
};
type Preview = { preview_hash: string; record: { preview: Result } };
const statusNames: { [key: string]: string } = {
  unlinked: "尚未关联",
  stale: "历史版本，不适用于当前稿",
  unsupported: "字段不支持",
  linked_preview: "已关联所选版本",
};
const goalNames: { [key: string]: string } = {
  not_evaluated: "未判定",
  indeterminate: "无法判断",
  met: "该版本目标满足",
  not_met: "该版本目标未满足",
};

export default function StudioDetectionPanel({
  state,
  onBusy,
}: {
  state: StudioState;
  onBusy: (value: boolean) => void;
}) {
  const base = studioBase(state.project) + "/detection";
  const [sources, setSources] = useState<Source[]>([]);
  const [selected, setSelected] = useState("");
  const [source, setSource] = useState<SourceText>();
  const [file, setFile] = useState<{
    name: string;
    format: string;
    data: string;
    sha: string;
  }>();
  const [submission, setSubmission] = useState("");
  const [provider, setProvider] = useState("");
  const [endpoint, setEndpoint] = useState("");
  const [providerVersion, setProviderVersion] = useState("unknown");
  const [field, setField] = useState("ai");
  const [metric, setMetric] = useState("ai");
  const [unit, setUnit] = useState("percent");
  const [goal, setGoal] = useState("exact_numeric_zero");
  const [scope, setScope] = useState("full_document");
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(0);
  const [mapping, setMapping] = useState(false);
  const [mappingConfirmed, setMappingConfirmed] = useState(false);
  const [transcription, setTranscription] = useState("");
  const [transcriptionReviewed, setTranscriptionReviewed] = useState(false);
  const [reviewer, setReviewer] = useState("");
  const [note, setNote] = useState("");
  const [legacy, setLegacy] = useState(false);
  const [origin, setOrigin] = useState("unknown");
  const [derivedFrom, setDerivedFrom] = useState("");
  const [adapterVersion, setAdapterVersion] = useState("unknown");
  const [semanticsSource, setSemanticsSource] = useState("");
  const [capabilityTime, setCapabilityTime] = useState("");
  const [lengthUnit, setLengthUnit] = useState("unknown");
  const [lengthLimit, setLengthLimit] = useState("");
  const [ledgerBusy, setLedgerBusy] = useState(false);
  const [preview, setPreview] = useState<Preview>();
  const [packet, setPacket] = useState<{
    request_id: string;
    preview_hash: string;
    report: unknown;
  }>();
  const [confirmed, setConfirmed] = useState(false);
  const [items, setItems] = useState<Record[]>([]);
  const [selectedReports, setSelectedReports] = useState<string[]>([]);
  const [comparisonMetrics, setComparisonMetrics] = useState("both");
  const [comparisonGoal, setComparisonGoal] = useState("exact_numeric_zero");
  const [comparison, setComparison] = useState<Comparison>();
  const [next, setNext] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    onBusy(busy || dirty || ledgerBusy);
  }, [busy, dirty, ledgerBusy, onBusy]);
  useEffect(() => () => onBusy(false), [onBusy]);
  useEffect(() => {
    let cancelled = false;
    void Promise.all([
      api<Source[]>(base + "/sources"),
      api<{ items: Record[]; next_offset: number | null }>(base + "/reports"),
    ])
      .then(([versions, reports]) => {
        if (!cancelled) {
          setSources(versions);
          setItems(reports.items);
          setNext(reports.next_offset);
        }
      })
      .catch((e) => {
        if (!cancelled) setError(String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [base]);

  function changed() {
    setDirty(true);
    setPreview(undefined);
    setPacket(undefined);
    setConfirmed(false);
    setNotice("");
  }
  async function action(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function reports(offset = 0) {
    setComparison(undefined);
    const result = await api<{ items: Record[]; next_offset: number | null }>(
      base + "/reports?offset=" + offset,
    );
    setItems((old) => (offset ? [...old, ...result.items] : result.items));
    setNext(result.next_offset);
  }
  async function loadFile(input: File) {
    setFile(undefined);
    if (input.size > 8_000_000) throw new Error("报告不得超过 8 MB。");
    const ext = input.name.split(".").at(-1)?.toLowerCase();
    const format = ext === "jpg" ? "jpeg" : ext;
    if (!format || !["json", "png", "jpeg", "pdf"].includes(format))
      throw new Error("请选择 JSON、PNG、JPEG 或 PDF。");
    const bytes = new Uint8Array(await input.arrayBuffer());
    let binary = "";
    for (const byte of bytes) binary += String.fromCharCode(byte);
    const sha = Array.from(
      new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
      (b) => b.toString(16).padStart(2, "0"),
    ).join("");
    setFile({ name: input.name, format, data: btoa(binary), sha });
    changed();
  }
  async function prepare() {
    if (!file) throw new Error("请先选择报告原件。");
    const choice = sources.find((s) => s.version_id === selected);
    if (mapping && (!choice || !source))
      throw new Error("请先选择并读取稿件版本。");
    const report = {
      document_id: choice?.document_id ?? null,
      version_id: choice?.version_id ?? null,
      filename: file.name,
      format: file.format,
      report_base64: file.data,
      submission_text: legacy ? "" : submission,
      transcription: legacy ? "" : transcription,
      transcription_reviewed: legacy ? false : transcriptionReviewed,
      reviewer,
      note,
      legacy_v01: legacy,
      evidence:
        origin !== "unknown" ||
        derivedFrom ||
        adapterVersion !== "unknown" ||
        semanticsSource ||
        capabilityTime ||
        lengthUnit !== "unknown" ||
        lengthLimit
          ? {
              origin,
              derived_from_report_id: derivedFrom || null,
              adapter_version: adapterVersion,
              semantics_source: semanticsSource,
              capability_confirmed_at: capabilityTime || null,
              length_unit: lengthUnit,
              length_limit: lengthLimit === "" ? null : Number(lengthLimit),
            }
          : null,
      mapping:
        !legacy && mapping && choice && source
          ? {
              schema_version: "0.2.0",
              document_version: choice.version_id,
              source_hash: source.source_hash,
              submission_hash: await hash(submission),
              raw_report_hash: file.sha,
              provider,
              endpoint,
              provider_version: providerVersion,
              scope,
              spans: [{ start, end }],
              preprocessing: "none",
              metric,
              field_path: field.split("/"),
              unit,
              interpretation: mappingConfirmed
                ? "author_confirmed"
                : "unverified",
              goal,
            }
          : null,
    };
    const result = await api<Preview>(base + "/preview", "POST", report);
    setPreview(result);
    setPacket({ request_id: uid(), preview_hash: result.preview_hash, report });
    setConfirmed(false);
  }
  async function original(item: Record) {
    const original = await api<{ base64: string; format: string }>(
      base + "/reports/" + item.id + "/original",
    );
    const bytes = Uint8Array.from(atob(original.base64), (c) =>
      c.charCodeAt(0),
    );
    const url = URL.createObjectURL(
      new Blob([bytes], { type: "application/octet-stream" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = `report-${item.id}.${original.format}`;
    void saveExportFromLink(a).catch(() => {});
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
  async function exportEvidence(item: Record) {
    const value = await api<unknown>(
      base + "/reports/" + item.id + "/evidence",
    );
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = `evidence-${item.id}.json`;
    void saveExportFromLink(a).catch(() => {});
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
  function result(value: Result) {
    return (
      <div className="studio-review">
        <strong>
          {statusNames[value.status] ?? value.status} ·{" "}
          {goalNames[value.goal_result] ?? value.goal_result}
        </strong>
        {value.metric && (
          <p>
            指标：
            {(
              {
                ai: "AI",
                suspected: "疑似",
                human: "人工",
                unknown: "未知",
              } as { [key: string]: string }
            )[value.metric] ?? value.metric}{" "}
            ·{" "}
            {value.goal === "exact_numeric_zero"
              ? "数值精确为零"
              : "报告显示零"}
          </p>
        )}
        <p>{value.reason}</p>
        {value.coverage !== undefined && (
          <p>覆盖所选稿件：{(value.coverage * 100).toFixed(1)}%</p>
        )}
        {value.field_value !== undefined && (
          <p>原始指标值：{JSON.stringify(value.field_value)}</p>
        )}
      </div>
    );
  }

  const selectedSource = sources.find((s) => s.version_id === selected);
  const ledgerPlan: DetectionPlan | null =
    !legacy &&
    mapping &&
    source &&
    selectedSource &&
    ["ai", "suspected"].includes(metric)
      ? {
          document_id: selectedSource.document_id,
          version_id: selectedSource.version_id,
          provider,
          endpoint,
          provider_version: providerVersion,
          scope,
          spans: [{ start, end }],
          goals: [{ metric, goal, field_path: field.split("/"), unit }],
        }
      : null;

  return (
    <section className="studio-panel" aria-label="检测报告管理">
      <h2>检测报告</h2>
      <p>
        保存报告原件并核对它对应哪一版稿件。导入资料不会上传正文；网关检测需另外确认上传与费用。人工转录和字段映射不代表服务真实性已验证。
      </p>
      <ZhuqueGatewayPanel
        key={`${selected}:${source?.source_hash ?? ""}`}
        base={base}
        source={
          source && selectedSource
            ? {
                ...source,
                document_id: selectedSource.document_id,
                version_id: selectedSource.version_id,
              }
            : undefined
        }
        onBusy={setBusy}
        onArchived={reports}
      />
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy || ledgerBusy} onChange={changed}>
        <legend>导入资料</legend>
        <label>
          报告原件
          <input
            type="file"
            accept=".json,.png,.jpg,.jpeg,.pdf"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void action(() => loadFile(f));
            }}
          />
        </label>
        {file && <p>已读取：{file.name}</p>}
        <label>
          <input
            type="checkbox"
            checked={legacy}
            onChange={(e) => setLegacy(e.target.checked)}
          />
          这是旧版 v0.1 记录（保留旧声明，不继承达标结论）
        </label>
        <details>
          <summary>报告来源与口径信息（可选）</summary>
          <label>
            原件取得方式
            <select value={origin} onChange={(e) => setOrigin(e.target.value)}>
              <option value="unknown">未确认</option>
              <option value="official_download">服务下载</option>
              <option value="api_response">接口响应</option>
              <option value="page_capture">网页截图</option>
              <option value="locally_rendered">本地生成的派生件</option>
            </select>
          </label>
          <label>
            派生自哪份已保存原件
            <select
              value={derivedFrom}
              onChange={(e) => setDerivedFrom(e.target.value)}
            >
              <option value="">无或未知</option>
              {items.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.payload.filename} · {r.id.slice(0, 8)}
                </option>
              ))}
            </select>
          </label>
          <label>
            适配工具版本
            <input
              value={adapterVersion}
              onChange={(e) => setAdapterVersion(e.target.value)}
            />
          </label>
          <label>
            指标含义的来源说明
            <textarea
              value={semanticsSource}
              onChange={(e) => setSemanticsSource(e.target.value)}
            />
          </label>
          <label>
            能力确认时间（含时区，可留空）
            <input
              value={capabilityTime}
              placeholder="2026-10-29T10:00:00+08:00"
              onChange={(e) => setCapabilityTime(e.target.value)}
            />
          </label>
          <label>
            长度限制单位
            <select
              value={lengthUnit}
              onChange={(e) => setLengthUnit(e.target.value)}
            >
              <option value="unknown">未知</option>
              <option value="unicode_characters">Unicode 字符</option>
              <option value="bytes">字节</option>
              <option value="tokens">Token</option>
            </select>
          </label>
          <label>
            服务长度上限（未知留空）
            <input
              type="number"
              min={1}
              value={lengthLimit}
              onChange={(e) => setLengthLimit(e.target.value)}
            />
          </label>
        </details>
        <label>
          关联稿件版本
          <select
            value={selected}
            onChange={(e) => {
              const id = e.target.value;
              setSelected(id);
              setSource(undefined);
              setSubmission("");
              const choice = sources.find((s) => s.version_id === id);
              if (choice)
                void action(async () => {
                  const data = await api<SourceText>(
                    `${base}/source/${choice.document_id}/${choice.version_id}`,
                  );
                  setSource(data);
                  setStart(0);
                  setEnd(Array.from(data.text).length);
                });
            }}
          >
            <option value="">暂不关联，仅保存原件</option>
            {sources.map((s) => (
              <option key={s.version_id} value={s.version_id}>
                {s.title} · {s.version_id.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
        {source && (
          <>
            <p>
              {source.current_version_id === selected
                ? "当前正式版本"
                : "历史或候选版本，不能沿用为当前稿结论"}
            </p>
            <details>
              <summary>查看所选原文</summary>
              <pre>{source.text}</pre>
            </details>
          </>
        )}
        <label>
          <input
            type="checkbox"
            checked={mapping}
            disabled={legacy}
            onChange={(e) => setMapping(e.target.checked)}
          />
          核对指标与文本关联（关闭时仅归档）
        </label>
        {mapping && !legacy && (
          <>
            <label>
              实际提交的文本
              <textarea
                value={submission}
                onChange={(e) => setSubmission(e.target.value)}
              />
            </label>
            <button
              disabled={!source}
              onClick={() => {
                setSubmission(source?.text ?? "");
                changed();
              }}
            >
              使用所选原文作为提交文本（请核对）
            </button>
            <label>
              检测服务名称
              <input
                value={provider}
                onChange={(e) => setProvider(e.target.value)}
              />
            </label>
            <label>
              服务端点或网页地址
              <input
                value={endpoint}
                onChange={(e) => setEndpoint(e.target.value)}
              />
            </label>
            <label>
              服务模型版本（未披露填 unknown）
              <input
                value={providerVersion}
                onChange={(e) => setProviderVersion(e.target.value)}
              />
            </label>
            <label>
              指标类别
              <select
                value={metric}
                onChange={(e) => setMetric(e.target.value)}
              >
                <option value="ai">AI</option>
                <option value="suspected">疑似</option>
                <option value="human">人工</option>
                <option value="unknown">未知</option>
              </select>
            </label>
            <label>
              报告字段路径（层级用 / 分隔）
              <input value={field} onChange={(e) => setField(e.target.value)} />
            </label>
            <label>
              指标单位
              <select value={unit} onChange={(e) => setUnit(e.target.value)}>
                <option value="percent">百分比</option>
                <option value="probability">0 到 1</option>
                <option value="unknown">未知</option>
              </select>
            </label>
            <label>
              本次目标
              <select value={goal} onChange={(e) => setGoal(e.target.value)}>
                <option value="exact_numeric_zero">原始数值精确为零</option>
                <option value="reported_zero">报告文字显示 0 或 0%</option>
              </select>
            </label>
            <label>
              检测范围
              <select value={scope} onChange={(e) => setScope(e.target.value)}>
                <option value="full_document">所选稿件全文</option>
                <option value="segments">单个片段</option>
              </select>
            </label>
            <label>
              开始字符位置
              <input
                type="number"
                min={0}
                value={start}
                onChange={(e) => setStart(Number(e.target.value))}
              />
            </label>
            <label>
              结束字符位置
              <input
                type="number"
                min={1}
                value={end}
                onChange={(e) => setEnd(Number(e.target.value))}
              />
            </label>
            <p>
              从 0 开始，结束位置不包含；换行和标点计入，表情按一个 Unicode
              字符计数。片段结果不合成为全文分数。
            </p>
            <label>
              <input
                type="checkbox"
                checked={mappingConfirmed}
                onChange={(e) => setMappingConfirmed(e.target.checked)}
              />
              我已核对指标含义与单位
            </label>
            {file && file.format !== "json" && (
              <>
                <label>
                  人工转录的 JSON
                  <textarea
                    value={transcription}
                    placeholder={'例如 {"ai":"0%"}，必须来自原件'}
                    onChange={(e) => setTranscription(e.target.value)}
                  />
                </label>
                <label>
                  转录复核人
                  <input
                    value={reviewer}
                    onChange={(e) => setReviewer(e.target.value)}
                  />
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={transcriptionReviewed}
                    onChange={(e) => setTranscriptionReviewed(e.target.checked)}
                  />
                  已逐项对照图片或 PDF 复核转录
                </label>
              </>
            )}
          </>
        )}
        <label>
          说明
          <textarea value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
        <button onClick={() => void action(prepare)}>预览报告导入</button>
      </fieldset>
      {preview && (
        <>
          {result(preview.record.preview)}
          <label>
            <input
              type="checkbox"
              disabled={busy || ledgerBusy}
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            我已核对预览，保存为证据记录
          </label>
          <button
            disabled={busy || ledgerBusy || !confirmed || !packet}
            onClick={() =>
              void action(async () => {
                await api(base + "/reports", "POST", {
                  ...packet,
                  author_confirmed: true,
                });
                setDirty(false);
                setConfirmed(false);
                setNotice("报告原件及预览已保存，正文未改变。");
                await reports();
              })
            }
          >
            确认保存报告
          </button>
        </>
      )}
      <button
        disabled={busy || ledgerBusy}
        onClick={() => {
          setDirty(false);
          setPreview(undefined);
          setPacket(undefined);
          setConfirmed(false);
          setNotice("已结束本次导入，可以切换页面。未保存内容不会自动归档。");
        }}
      >
        结束本次导入
      </button>
      <h3>已保存的报告</h3>
      <button
        disabled={busy || ledgerBusy}
        onClick={() => void action(() => reports())}
      >
        刷新报告状态
      </button>
      {!!items.length && (
        <fieldset disabled={busy || ledgerBusy}>
          <legend>比较已保存报告</legend>
          <p>先在下方勾选报告。只比较所选记录，不代表全部检测尝试的成功率。</p>
          <label>
            比较哪些指标
            <select
              value={comparisonMetrics}
              onChange={(e) => {
                setComparisonMetrics(e.target.value);
                setComparison(undefined);
              }}
            >
              <option value="both">AI 和疑似都满足</option>
              <option value="ai">只看 AI</option>
              <option value="suspected">只看疑似</option>
            </select>
          </label>
          <label>
            比较目标
            <select
              value={comparisonGoal}
              onChange={(e) => {
                setComparisonGoal(e.target.value);
                setComparison(undefined);
              }}
            >
              <option value="exact_numeric_zero">数值精确为零</option>
              <option value="reported_zero">报告显示零</option>
            </select>
          </label>
          <button
            disabled={!selectedReports.length}
            onClick={() =>
              void action(async () => {
                const metrics =
                  comparisonMetrics === "both"
                    ? ["ai", "suspected"]
                    : [comparisonMetrics];
                setComparison(
                  await api<Comparison>(base + "/comparison", "POST", {
                    report_ids: selectedReports,
                    goals: metrics.map((metric) => ({
                      metric,
                      goal: comparisonGoal,
                    })),
                  }),
                );
              })
            }
          >
            比较所选报告（{selectedReports.length}）
          </button>
        </fieldset>
      )}
      {comparison && <DetectionComparisonView value={comparison} />}
      {!items.length && <p>尚无报告。</p>}
      {items.map((item) => (
        <article key={item.id} className="studio-review">
          <h4>{item.payload.filename}</h4>
          <label>
            <input
              type="checkbox"
              disabled={busy || ledgerBusy}
              checked={selectedReports.includes(item.id)}
              onChange={(e) => {
                setSelectedReports((old) =>
                  e.target.checked
                    ? [...old, item.id]
                    : old.filter((id) => id !== item.id),
                );
                setComparison(undefined);
              }}
            />
            选择比较：{item.payload.filename} · {item.id.slice(0, 8)}
          </label>
          <p>{item.created_at}</p>
          {result(item.current_result)}
          <p>{item.payload.note}</p>
          <details>
            <summary>查看归属与保存时的判定</summary>
            <p>
              文档：{item.document_id ?? "未关联"}
              <br />
              版本：{item.version_id ?? "未关联"}
            </p>
            <p>原件 SHA-256：{item.report_hash}</p>
            {item.payload.mapping && (
              <p>
                检测来源：{item.payload.mapping.provider}
                <br />
                端点：{item.payload.mapping.endpoint}
                <br />
                服务版本：{item.payload.mapping.provider_version}
                <br />
                指标字段：{item.payload.mapping.field_path.join(" / ")}
              </p>
            )}
            {item.payload.transcription_reviewed && (
              <p>人工转录复核人：{item.payload.reviewer}</p>
            )}
            {result(item.payload.preview)}
          </details>
          <button
            disabled={busy || ledgerBusy}
            onClick={() => void action(() => original(item))}
          >
            导出报告原件
          </button>
          <button
            disabled={busy || ledgerBusy}
            onClick={() => void action(() => exportEvidence(item))}
          >
            导出完整证据
          </button>
        </article>
      ))}
      {next !== null && (
        <button
          disabled={busy || ledgerBusy}
          onClick={() => void action(() => reports(next))}
        >
          更多报告
        </button>
      )}
      <DetectionLedger
        base={base}
        plan={ledgerPlan}
        reports={items}
        disabled={busy}
        onBusy={setLedgerBusy}
      />
    </section>
  );
}
