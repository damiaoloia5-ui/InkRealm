import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import WritingAdvice from "./WritingAdvice";

type Purpose = "usage" | "diagnostics";
type Local = {
  signed_in: boolean;
  configured: boolean;
  enabled: Record<Purpose, boolean>;
  paused: boolean;
  dropped: number;
  withdrawals: string[];
  queue: { event: Record<string, unknown>; attempts: number }[];
  receipts: Record<string, unknown>[];
};
type Entry = {
  id: string;
  kind: string;
  state: string;
  created: number;
  content: Record<string, unknown>;
};
type Remote = {
  items: Entry[];
  consents: { purpose: Purpose; enabled: boolean }[];
};
type ExportJob = { id: string; page: number; count: number; total: number; state: string };
const features = {
  book_title: "书名",
  book_blurb: "简介",
  outline: "大纲",
  scene_outline: "细纲",
  prose: "正文",
  source_outline: "拆书",
  world_workshop: "世界与剧情",
};
const states: Record<string, string> = {
  received: "已收到",
  in_progress: "正在处理",
  needs_info: "需要补充说明",
  resolved: "已处理",
  active: "已保存",
};
const ratings: Record<string, string> = {
  partly: "有帮助，但还需改进",
  helpful: "有帮助",
  unhelpful: "没有帮助",
};
const reasons: Record<string, string> = {
  quality: "内容质量",
  consistency: "前后矛盾",
  repetition: "重复啰嗦",
  instructions: "没有按要求写",
  usability: "操作不方便",
  other: "其他",
};
const names: Record<string, string> = {
  usage: "功能统计",
  diagnostics: "错误类别",
  feedback: "问题反馈",
  sample: "分享样例",
  privacy_deletion: "删除回执",
};

export default function PrivacyPanel() {
  const [open, setOpen] = useState(false),
    [local, setLocal] = useState<Local>(),
    [remote, setRemote] = useState<Remote>();
  const [busy, setBusy] = useState(false),
    [message, setMessage] = useState("");
  const [preview, setPreview] = useState<{
    kind: string;
    value: Record<string, unknown>;
  }>();
  const [deleteConfirmed, setDeleteConfirmed] = useState(false);
  const [exportJob, setExportJob] = useState<ExportJob>();
  const pauseExport = useRef(false);
  useEffect(() => () => { pauseExport.current = true; }, []);
  async function exportData() {
    setBusy(true); setMessage(""); pauseExport.current = false;
    try {
      let job = await api<ExportJob>("/cloud/privacy/export-jobs", "POST");
      setExportJob(job);
      while (job.state === "pending" && !pauseExport.current) {
        job = await api<ExportJob>(`/cloud/privacy/export-jobs/${job.id}`, "POST", { page: job.page });
        setExportJob(job);
      }
      setMessage(job.state === "complete" ? "导出完成，已分成多页保存在加密资料柜。" : "已暂停，再次点击导出可继续。");
    } catch (error) { setMessage(String(error)); }
    finally { setBusy(false); }
  }
  const dialog = useRef<HTMLDialogElement>(null),
    entry = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (open) {
      dialog.current?.showModal();
      void api<Local>("/cloud/privacy")
        .then(setLocal)
        .catch((e) => setMessage(String(e)));
    }
  }, [open]);
  async function run(action: () => Promise<unknown>, success = "已保存。") {
    setBusy(true);
    setMessage("");
    try {
      await action();
      setMessage(success);
    } catch (e) {
      setMessage(String(e));
    } finally {
      try {
        setLocal(await api<Local>("/cloud/privacy"));
      } catch {
        /* Keep the original failure message. */
      }
      setBusy(false);
    }
  }
  async function refresh() {
    setRemote(await api<Remote>("/cloud/privacy/remote"));
  }
  function close() {
    if (busy) return;
    dialog.current?.close();
    setOpen(false);
    setPreview(undefined);
    setRemote(undefined);
    setMessage("");
    setDeleteConfirmed(false);
    entry.current?.focus();
  }
  return (
    <>
      <button
        ref={entry}
        className="privacy-entry"
        onClick={() => setOpen(true)}
      >
        隐私与反馈
      </button>
      {open && (
        <dialog
          ref={dialog}
          className="account-dialog privacy-dialog"
          onCancel={(e) => {
            e.preventDefault();
            close();
          }}
        >
          <header>
            <h2>隐私与反馈</h2>
            <button onClick={close} disabled={busy}>
              关闭
            </button>
          </header>
          <p>
            小说始终保存在本机。以下两项默认关闭；自愿开启也不会上传正文、书名、提示词、文件路径或密钥。关闭不会删除之前已发送的记录。
          </p>
          {!local?.signed_in && (
            <p className="account-note">
              {local && !local.configured
                ? "账号服务尚未开放，暂时不能发送反馈。你仍可在本地正常写作。"
                : "需要发送时，请先在“我的账号”登录。未登录也能正常写作。"}
            </p>
          )}
          <fieldset disabled={busy}>
            <legend>可选统计</legend>
            {(["usage", "diagnostics"] as Purpose[]).map((p) => (
              <label key={p}>
                <input
                  type="checkbox"
                  checked={local?.enabled[p] ?? false}
                  disabled={!local?.signed_in && !local?.enabled[p]}
                  onChange={(e) =>
                    void run(() =>
                      api("/cloud/privacy/consent", "PUT", {
                        purpose: p,
                        enabled: e.target.checked,
                      }),
                    )
                  }
                />
                {p === "usage"
                  ? "帮助了解哪些功能有用（保留 90 天）"
                  : "发送固定错误类别，帮助排查故障（保留 30 天）"}
              </label>
            ))}
            <p className="account-note">
              统计只记录功能类别、版本、结果、耗时区间和随机编号。当前自动统计覆盖正文候选保存、正式接受正文和剧情方案采纳；不会补发开启前的操作。账号关联记录并非完全匿名。
            </p>
            <p>
              待发送 {local?.queue.length ?? 0} 条 · 本机保留发送回执{" "}
              {local?.receipts.length ?? 0} 条
              {local?.dropped
                ? ` · 队列满后丢弃了 ${local.dropped} 条可选统计`
                : ""}
            </p>
            <p className="account-note">
              每次启动默认暂停发送。最多缓存 200 条；失败最多重试 5
              次。发送失败不会影响作品保存。
            </p>
            {!!local?.withdrawals.length && (
              <p className="account-warning">
                本机已停止相关采集；仍有撤回设置等待联网同步。点击“同步设置与待发送记录”重试。
              </p>
            )}
            <div className="account-actions">
              <button
                disabled={!local?.signed_in}
                onClick={() =>
                  void run(() =>
                    api("/cloud/privacy/pause", "PUT", {
                      paused: !local?.paused,
                    }),
                  )
                }
              >
                {local?.paused ? "允许发送本次会话的统计" : "暂停发送"}
              </button>
              <button
                disabled={!local?.signed_in}
                onClick={() =>
                  void run(
                    () => api("/cloud/privacy/send", "POST"),
                    "同步完成；暂停期间不会发送统计。",
                  )
                }
              >
                同步设置与待发送记录
              </button>
              <button
                onClick={() =>
                  void run(() => api("/cloud/privacy/queue", "DELETE"))
                }
              >
                清空待发送
              </button>
            </div>
            <details>
              <summary>逐条查看待发送内容</summary>
              {local?.queue.map((row) => (
                <pre key={String(row.event.event_id)}>
                  {JSON.stringify(row.event, null, 2)}
                  <br />
                  已尝试 {row.attempts} 次
                </pre>
              ))}
              {!local?.queue.length && <p>没有待发送记录。</p>}
            </details>
          </fieldset>
          <details>
            <summary>遇到问题？提交反馈</summary>
            <p>
              填写问题后先预览。只发送你填写的文字，请勿填写账号密码或模型密钥。反馈保留
              180 天。
            </p>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const form = new FormData(e.currentTarget);
                setPreview({
                  kind: "feedback",
                  value: {
                    id: crypto.randomUUID().replaceAll("-", ""),
                    feature_id: form.get("feature"),
                    rating: form.get("rating"),
                    reason: form.get("reason"),
                    message: form.get("message"),
                    preview_confirmed: true,
                  },
                });
              }}
            >
              <label>
                相关功能
                <select name="feature">
                  {Object.entries(features).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                使用感受
                <select name="rating">
                  <option value="partly">有帮助，但还需改进</option>
                  <option value="helpful">有帮助</option>
                  <option value="unhelpful">没有帮助</option>
                </select>
              </label>
              <label>
                问题类型
                <select name="reason">
                  <option value="quality">内容质量</option>
                  <option value="consistency">前后矛盾</option>
                  <option value="repetition">重复啰嗦</option>
                  <option value="instructions">没有按要求写</option>
                  <option value="usability">操作不方便</option>
                  <option value="other">其他</option>
                </select>
              </label>
              <label>
                问题说明
                <textarea
                  name="message"
                  required
                  maxLength={2000}
                  rows={4}
                  placeholder="例如：生成简介后，我找不到修改和保存的位置。"
                />
              </label>
              <button disabled={busy}>预览反馈</button>
            </form>
          </details>
          <details>
            <summary>自愿分享一小段写作样例</summary>
            <p>
              仅用于内部改进和评估，保留 180
              天；不会自动用于第三方训练或公开展示。请先删除姓名、联系方式和不愿分享的内容。不自动附加书房中的任何资料。
            </p>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                setPreview({
                  kind: "samples",
                  value: {
                    id: crypto.randomUUID().replaceAll("-", ""),
                    feature_id: f.get("feature"),
                    input_text: f.get("input"),
                    output_text: f.get("output"),
                    edited_text: f.get("edited"),
                    context_text: f.get("context"),
                    rights_confirmed: true,
                    preview_confirmed: true,
                    purpose: "internal_evaluation_only",
                  },
                });
              }}
            >
              <label>
                相关功能
                <select name="feature">
                  {Object.entries(features).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
              {[
                ["input", "你提出的要求（可留空）"],
                ["output", "需要改进的结果"],
                ["edited", "你修改后的版本（可留空）"],
                ["context", "理解这个例子所需的说明（可留空）"],
              ].map(([k, label]) => (
                <label key={k}>
                  {label}
                  <textarea
                    name={k}
                    required={k === "output"}
                    maxLength={k === "context" ? 2000 : 4000}
                    rows={3}
                  />
                </label>
              ))}
              <label>
                <input type="checkbox" required />
                我有权分享上述内容；其中没有未经授权的拆书或导入作品片段。
              </label>
              <button disabled={busy}>预览本次分享</button>
            </form>
          </details>
          {preview && (
            <section className="privacy-preview">
              <h3>最后确认：只发送以下内容</h3>
              {preview.kind === "feedback" && (
                <>
                  <p>使用感受：{ratings[String(preview.value.rating)]}</p>
                  <p>问题类型：{reasons[String(preview.value.reason)]}</p>
                </>
              )}
              {Object.entries(preview.value)
                .filter(([k]) =>
                  [
                    "message",
                    "input_text",
                    "output_text",
                    "edited_text",
                    "context_text",
                  ].includes(k),
                )
                .map(([k, v]) => (
                  <p className="notice-body" key={k}>
                    {
                      (
                        {
                          message: "问题说明",
                          input_text: "要求",
                          output_text: "结果",
                          edited_text: "修改后",
                          context_text: "补充说明",
                        } as Record<string, string>
                      )[k]
                    }
                    ：{String(v) || "（空）"}
                  </p>
                ))}
              <p>
                功能：
                {features[preview.value.feature_id as keyof typeof features]}
                。确认后，服务器会保存这份副本；可在下方撤回删除。
              </p>
              <div className="account-actions">
                <button
                  disabled={busy || !local?.signed_in}
                  onClick={() =>
                    void run(async () => {
                      await api(
                        `/cloud/privacy/${preview.kind}`,
                        "POST",
                        preview.value,
                      );
                      setPreview(undefined);
                      await refresh();
                    }, "已收到。下方可查看问题编号和处理进度。")
                  }
                >
                  确认发送这份内容
                </button>
                <button disabled={busy} onClick={() => setPreview(undefined)}>
                  取消，返回修改
                </button>
              </div>
            </section>
          )}
          {exportJob?.state === "pending" && <div className="account-actions">
            {busy ? <button onClick={() => { pauseExport.current = true; }}>暂停导出</button> :
              <button onClick={() => void run(async () => {
                await api(`/cloud/privacy/export-jobs/${exportJob.id}`, "DELETE"); setExportJob(undefined);
              }, "已清除未完成的导出，可以重新开始。")}>重新开始导出</button>}
          </div>}
          <fieldset disabled={busy || !local?.signed_in}>
            <legend>查看与管理已发送数据</legend>
            {exportJob && <p role="status">已处理 {exportJob.count} / {exportJob.total} 条</p>}
            <div className="account-actions">
              <button onClick={() => void run(refresh, "已获取云端记录。")}>
                刷新记录与处理进度
              </button>
              <button
                onClick={() =>
                  void exportData()
                }
              >
                导出到加密资料柜
              </button>
            </div>
            {remote?.consents.map((c) => (
              <p className="account-note" key={c.purpose}>
                服务器上的{names[c.purpose]}：{c.enabled ? "已同意" : "已关闭"}
                。本机开关与暂停状态仍单独生效。
              </p>
            ))}
            {remote?.items.map((item) => (
              <article key={item.id}>
                <h4>
                  {names[item.kind] ?? "记录"} ·{" "}
                  {states[item.state] ?? "已保存"}
                </h4>
                <p className="account-note">
                  编号 {item.id} ·{" "}
                  {new Date(item.created * 1000).toLocaleString()}
                </p>
                {["feedback", "sample"].includes(item.kind) && (
                  <>
                    <p>
                      相关功能：
                      {features[
                        item.content.feature_id as keyof typeof features
                      ] ?? "其他"}
                    </p>
                    {item.kind === "feedback" && (
                      <p>
                        {ratings[String(item.content.rating)]} ·{" "}
                        {reasons[String(item.content.reason)]}
                      </p>
                    )}
                    {Object.entries({
                      message: "问题说明",
                      input_text: "你提出的要求",
                      output_text: "需要改进的结果",
                      edited_text: "你修改后的版本",
                      context_text: "补充说明",
                    }).map(([key, label]) =>
                      typeof item.content[key] === "string" &&
                      item.content[key] ? (
                        <p className="notice-body" key={key}>
                          {label}：{String(item.content[key])}
                        </p>
                      ) : null,
                    )}
                  </>
                )}
                <details>
                  <summary>查看原始记录（排查问题时使用）</summary>
                  <pre>{JSON.stringify(item.content, null, 2)}</pre>
                </details>
                {item.kind !== "privacy_deletion" && (
                  <button
                    onClick={() =>
                      void run(async () => {
                        await api(`/cloud/privacy/data/${item.id}`, "DELETE");
                        await refresh();
                      }, "已删除在线记录及关联评估材料；旧备份恢复前会执行删除记录。")
                    }
                  >
                    撤回并删除这条记录
                  </button>
                )}
              </article>
            ))}
            {remote && !remote.items.length && <p>还没有发送记录。</p>}
            <label>
              <input
                type="checkbox"
                checked={deleteConfirmed}
                onChange={(e) => setDeleteConfirmed(e.target.checked)}
              />
              删除我在云端发送的统计、反馈、样例及关联评估材料。本地小说和账号保留。
            </label>
            <button
              disabled={!deleteConfirmed}
              onClick={() =>
                void run(async () => {
                  await api("/cloud/privacy/deletion", "POST", {
                    confirmed: true,
                  });
                  setDeleteConfirmed(false);
                  await refresh();
                }, "在线数据已删除，采集已停止。加密删除记录防止旧备份恢复；备份文件按最长 30 天窗口清理。")
              }
            >
              执行云端数据删除
            </button>
            <p className="account-note">
              删除回执会列明在线删除结果和备份清理期限。已发送内容由服务器解密处理；它与仅在本机保存的小说不同。
            </p>
          </fieldset>
          <WritingAdvice />
          <p role="status" aria-live="polite">
            {message}
          </p>
        </dialog>
      )}
    </>
  );
}
