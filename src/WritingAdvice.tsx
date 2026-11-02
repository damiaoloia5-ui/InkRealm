import { useState } from "react";
import { api } from "./api";

type Advice = {
  configured: boolean;
  enabled: boolean;
  active_version: string | null;
  candidate: { version: string; notes: string } | null;
  advice: { id: string; name: string; instruction: string; genres: string[] }[];
};
export default function WritingAdvice() {
  const [state, setState] = useState<Advice>(),
    [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function run(path: string, method: string, body?: unknown) {
    setBusy(true);
    try {
      setState(await api<Advice>(path, method, body));
      setMessage("已更新。停用后恢复软件内置规则，已保存正文不变。");
    } catch (e) {
      setMessage(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <details>
      <summary>自愿试用新版写作建议</summary>
      <p>
        只试用经过独立评审、签名发布的预设建议，不会自动改写正文。先在作品中保存“写作要求”，建议才会按题材和任务生效；作者要求始终优先。
      </p>
      <div className="account-actions">
        <button
          disabled={busy}
          onClick={() => void run("/cloud/writing-advice", "GET")}
        >
          查看当前建议
        </button>
        <button
          disabled={busy}
          onClick={() => void run("/cloud/writing-advice/check", "POST")}
        >
          检查可试用版本
        </button>
      </div>
      {state && (
        <>
          <p>
            {state.active_version
              ? `正在试用 ${state.active_version}`
              : "当前使用软件内置规则"}
            {!state.configured && "。正式签名服务尚未开放。"}
          </p>
          {state.candidate && (
            <>
              <h4>可试用版本 {state.candidate.version}</h4>
              <p>{state.candidate.notes}</p>
              {state.advice.map((item) => (
                <article key={item.id}>
                  <strong>{item.name}</strong>
                  <p>{item.instruction}</p>
                  <p className="account-note">
                    {item.genres.length
                      ? `只适用：${item.genres.join("、")}`
                      : "按任务使用；不强加题材模板"}
                  </p>
                </article>
              ))}
              <button
                disabled={busy}
                onClick={() =>
                  void run("/cloud/writing-advice/trial", "PUT", {
                    enabled: true,
                  })
                }
              >
                我已阅读，开始试用此版本
              </button>
            </>
          )}
          <button
            disabled={busy || !state.enabled}
            onClick={() =>
              void run("/cloud/writing-advice/trial", "PUT", { enabled: false })
            }
          >
            停止试用，恢复内置规则
          </button>
        </>
      )}
      <p className="account-note">
        试用期间每半小时检查撤回；离线超过 24
        小时自动恢复内置规则，新版本需要重新确认。此处不调用模型，也不消耗你的模型额度。
      </p>
      <p role="status">{message}</p>
    </details>
  );
}
