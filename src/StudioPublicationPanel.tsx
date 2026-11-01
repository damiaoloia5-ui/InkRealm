import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";

export type DefaultRelease = {
  id: string;
  active: boolean;
  scope: {
    model: string;
    task_type: string;
    text_types: string[];
    plan_version_ids?: string[];
  };
};
type Status = {
  eligible: boolean;
  reasons: string[];
  scope: DefaultRelease["scope"] | null;
  decisions: { request: { decision: string; note: string } }[];
  releases: DefaultRelease[];
};

export default function StudioPublicationPanel({
  base,
  study,
  onBusy,
}: {
  base: string;
  study: string;
  onBusy: (v: boolean) => void;
}) {
  const [status, setStatus] = useState<Status>();
  const [decision, setDecision] = useState("keep_experimental");
  const [reviewer, setReviewer] = useState("作者");
  const [note, setNote] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const ids = useRef(new Map<string, string>());
  const url = `${base}/evaluations/${study}/publication`;
  useEffect(() => {
    let active = true;
    api<Status>(url)
      .then((s) => {
        if (active) setStatus(s);
      })
      .catch((e) => {
        if (active) setError(String(e));
      });
    return () => {
      active = false;
    };
  }, [url]);
  async function submit(target: string, body: Record<string, unknown>) {
    const key = JSON.stringify([target, body]);
    if (!ids.current.has(key)) ids.current.set(key, uid());
    setBusy(true);
    onBusy(true);
    setError("");
    try {
      await api(target, "POST", { ...body, request_id: ids.current.get(key) });
      setStatus(await api<Status>(url));
      setConfirmed(false);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }
  return (
    <details>
      <summary>默认配置发布与撤回</summary>
      <fieldset disabled={busy} onChange={() => setConfirmed(false)}>
        <legend>阅读证据与发布范围</legend>
        {error && <PlainError error={error} />}
        {status && (
          <>
            <p>
              {status.eligible
                ? "本地证据满足发布校验，仍须作者确认。"
                : "当前不能设为默认。"}
            </p>
            <ul>
              {status.reasons.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
            {status.scope && (
              <p>
                仅本作品 · {status.scope.model} · {status.scope.task_type} ·{" "}
                {status.scope.text_types.join(" / ")}
                {status.scope.plan_version_ids &&
                  ` · 仅规划版本 ${status.scope.plan_version_ids.map((id) => id.slice(0, 12)).join(" / ")}`}
                。不扩展为其他模型或体裁已验证。
              </p>
            )}
            <label>
              发布决定
              <select
                value={decision}
                onChange={(e) => setDecision(e.target.value)}
              >
                <option value="keep_experimental">保留实验状态</option>
                <option value="publish_default">发布为限定范围默认配置</option>
              </select>
            </label>
            <label>
              发布复核人
              <input
                value={reviewer}
                onChange={(e) => setReviewer(e.target.value)}
                maxLength={200}
              />
            </label>
            <label>
              发布或撤回说明
              <textarea
                value={note}
                onChange={(e) => setNote(e.target.value)}
                maxLength={4000}
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => {
                  e.stopPropagation();
                  setConfirmed(e.target.checked);
                }}
              />
              确认复核证据与上述范围
            </label>
            <button
              disabled={
                !confirmed ||
                !reviewer.trim() ||
                !note.trim() ||
                (decision === "publish_default" && !status.eligible)
              }
              onClick={() =>
                void submit(url, { decision, reviewer, note, confirmed })
              }
            >
              保存发布决定
            </button>
            <p>
              保留实验状态只记录本次决定，不撤回已有发布；撤回请使用下方对应按钮。
            </p>
            {status.decisions.map((d, i) => (
              <p key={i}>
                {d.request.decision === "publish_default"
                  ? "已记录默认发布"
                  : "已记录保留实验"}
                ：{d.request.note}
              </p>
            ))}
            {status.releases.map((r) => (
              <div key={r.id}>
                <p>
                  {r.active ? "默认发布有效" : "默认发布已失效或撤回"} ·{" "}
                  {r.scope.model} · {r.scope.task_type}
                </p>
                {r.active && (
                  <button
                    disabled={!confirmed || !reviewer.trim() || !note.trim()}
                    onClick={() =>
                      void submit(`${base}/default-releases/${r.id}/withdraw`, {
                        reviewer,
                        note,
                        confirmed,
                      })
                    }
                  >
                    撤回这份默认发布
                  </button>
                )}
              </div>
            ))}
          </>
        )}
      </fieldset>
    </details>
  );
}

export function DefaultReleaseSelector({
  base,
  task,
  textType,
  planVersion,
  disabled,
  onSelect,
}: {
  base: string;
  task: string;
  textType: string;
  planVersion?: string;
  disabled: boolean;
  onSelect: (release: DefaultRelease) => Promise<void>;
}) {
  const [releases, setReleases] = useState<DefaultRelease[]>([]);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api<DefaultRelease[]>(base + "/default-releases")
      .then((r) => {
        if (active) setReleases(r);
      })
      .catch((e) => {
        if (active) setError(String(e));
      });
    return () => {
      active = false;
    };
  }, [base, task, textType]);
  const options = releases.filter(
    (r) =>
      r.active &&
      r.scope.task_type === task &&
      r.scope.text_types.includes(textType) &&
      (task !== "scene_draft" ||
        (!!planVersion && !!r.scope.plan_version_ids?.includes(planVersion))),
  );
  const chosen = options.find((r) => r.id === selected);
  return (
    <fieldset disabled={disabled}>
      <legend>使用已评默认配置</legend>
      {error && <PlainError error={error} />}
      {!options.length ? (
        <p>当前步骤没有适用的已评默认发布，可继续使用明确授权的实验配置。</p>
      ) : (
        <>
          <label>
            默认发布
            <select
              value={selected}
              onChange={(e) => setSelected(e.target.value)}
            >
              <option value="">选择已评范围</option>
              {options.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.scope.model} · {r.scope.task_type} · {r.id.slice(0, 8)}
                </option>
              ))}
            </select>
          </label>
          <button
            disabled={!chosen}
            onClick={() => {
              if (chosen) void onSelect(chosen);
            }}
          >
            授权此默认配置，最多 6 次调用
          </button>
        </>
      )}
    </fieldset>
  );
}
