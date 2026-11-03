import PlainError from "./PlainError";
import { useState } from "react";
import {
  command,
  studioBase,
  uid,
  type Chapter,
  type ChapterState,
  type StudioState,
} from "./studio";
export default function StudioPreferencePanel({
  state,
  chapter,
  details,
  onBusy,
  onChanged,
}: {
  state: StudioState;
  chapter?: Chapter;
  details?: ChapterState;
  onBusy: (v: boolean) => void;
  onChanged: () => Promise<void>;
}) {
  const base = studioBase(state.project);
  const [rule, setRule] = useState("");
  const [reason, setReason] = useState("");
  const [scope, setScope] = useState("local");
  const [scene, setScene] = useState("");
  const [entity, setEntity] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  async function act(task: () => Promise<void>) {
    setBusy(true);
    onBusy(true);
    setError("");
    try {
      await task();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }
  return (
    <div className="studio-panel">
      <h2>留下你的写法</h2>
      <p>
        一次修改默认只影响当前稿件。需要沿用时，记录来源、提出偏好，再明确确认使用范围。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy}>
        <legend>从当前正式稿提出偏好</legend>
        <label>
          希望沿用的规则
          <textarea
            value={rule}
            onChange={(e) => setRule(e.target.value)}
            maxLength={4000}
          />
        </label>
        <label>
          来源与原因
          <input
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            maxLength={2000}
          />
        </label>
        <label>
          使用范围
          <select value={scope} onChange={(e) => setScope(e.target.value)}>
            <option value="local">指定人物 / 章纲场景</option>
            <option value="project">本作品全书</option>
          </select>
        </label>
        {scope === "local" && (
          <>
            <label>
              人物 ID（逗号分隔，可留空）
              <input
                value={entity}
                onChange={(e) => setEntity(e.target.value)}
              />
            </label>
            <label>
              章纲节点 ID（逗号分隔，可留空）
              <input value={scene} onChange={(e) => setScene(e.target.value)} />
            </label>
          </>
        )}
        <button
          disabled={
            !chapter ||
            !details?.acceptance.current_version ||
            !rule.trim() ||
            !reason.trim() ||
            (scope === "local" && !scene.trim() && !entity.trim())
          }
          onClick={() =>
            void act(async () => {
              const eventId = uid();
              await command(`${base}/preferences/event`, {
                event_id: eventId,
                chapter_id: chapter?.id,
                document_version: details?.acceptance.current_version,
                actor: "author",
                action: "requested",
                reason,
              });
              await command(`${base}/preferences/propose`, {
                preference_id: uid(),
                rule_text: rule,
                proposed_by: "author",
                event_refs: [eventId],
                scope: {
                  level: scope,
                  entities:
                    scope === "local"
                      ? entity
                          .split(",")
                          .map((v) => v.trim())
                          .filter(Boolean)
                      : [],
                  scenes:
                    scope === "local"
                      ? scene
                          .split(",")
                          .map((v) => v.trim())
                          .filter(Boolean)
                      : [],
                  genres: [],
                },
              });
              await onChanged();
              setNotice("偏好已提出，确认范围后才会用于后续生成。");
            })
          }
        >
          记录来源并提出偏好
        </button>
      </fieldset>
      <label>
        <input
          type="checkbox"
          checked={confirmed}
          onChange={(e) => setConfirmed(e.target.checked)}
        />
        我已阅读下方规则与范围，确认本次启用或撤回操作
      </label>
      {state.preferences.preferences.map((p) => (
        <div key={p.id} className="studio-review">
          <h3>{p.payload.rule_text}</h3>
          <p>状态：{p.status === "active" ? "已启用" : p.status === "revoked" ? "已撤回" : "等待确认"}</p>
          <details>
            <summary>查看适用范围详情</summary>
            <pre>{JSON.stringify(p.payload.scope, null, 2)}</pre>
          </details>
          <button
            disabled={busy || !confirmed || p.status === "revoked"}
            onClick={() =>
              void act(async () => {
                await command(`${base}/preferences/change`, {
                  preference_id: p.id,
                  operation: p.status === "active" ? "revoke" : "activate",
                  expected_revision: state.preferences.revision,
                  proposal_hash: p.fingerprint,
                  confirmed_scope: p.payload.scope,
                  actor: "author",
                  reason: reason || "作者在偏好页核对并确认",
                  request_id: uid(),
                  author_confirmed: true,
                });
                setConfirmed(false);
                await onChanged();
                setNotice("偏好状态已更新，依赖旧偏好的运行需重新核对。");
              })
            }
          >
            {p.status === "active"
              ? "撤回此偏好"
              : p.status === "revoked"
                ? "已撤回"
                : "确认范围并启用"}
          </button>
        </div>
      ))}
    </div>
  );
}
