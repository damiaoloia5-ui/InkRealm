import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { studioBase, uid } from "./studio";
import { useCompositionGuard } from "./ime";
import type { Project } from "./planning";

type Stage =
  "planning" | "title" | "synopsis" | "draft" | "review" | "revision";
type Rule = {
  key: string;
  instruction: string;
  mode: "prefer" | "require" | "avoid";
  stages: Stage[];
  genres: string[];
  opening_only: boolean;
  exception: string;
  source: string;
};
type Profile = {
  genre: string;
  narrative_person: "first" | "third";
  urban_opening: boolean;
  rules: Rule[];
};
type Version = { id: string; revision: number; profile: Profile };
type State = {
  revision: number;
  current: Version | null;
  history: { id: string; revision: number }[];
  common: {
    key: string;
    instruction: string;
    exception: string;
    source: string;
  }[];
};
type Snapshot = {
  included: (Rule & { level: string })[];
  excluded: (Rule & { reason: string })[];
  conflicts: { keys: string[]; reason: string }[];
  version_id: string;
};
const stages: [Stage, string][] = [
  ["planning", "规划"],
  ["title", "书名"],
  ["synopsis", "简介"],
  ["draft", "正文生成"],
  ["review", "诊断"],
  ["revision", "局部修订"],
];
const initial: Profile = {
  genre: "其他",
  narrative_person: "third",
  urban_opening: false,
  rules: [],
};

export default function StudioWritingRules({
  project,
  onBusy,
}: {
  project: Project;
  onBusy: (value: boolean) => void;
}) {
  const base = `${studioBase(project)}/writing-rules`;
  const [state, setState] = useState<State>();
  const [profile, setProfile] = useState<Profile>(initial);
  const [baseline, setBaseline] = useState(JSON.stringify(initial));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [stage, setStage] = useState<Stage>("draft");
  const [position, setPosition] = useState(1);
  const [snapshot, setSnapshot] = useState<Snapshot | null>();
  const pending = useRef<
    | { request_id: string; expected_revision: number; profile: Profile }
    | undefined
  >(undefined);
  const ime = useCompositionGuard();
  const dirty = JSON.stringify(profile) !== baseline;
  useEffect(() => {
    let active = true;
    void api<State>(base)
      .then((value) => {
        if (!active) return;
        setState(value);
        const loaded = value.current?.profile ?? initial;
        setProfile(loaded);
        setBaseline(JSON.stringify(loaded));
      })
      .catch((e) => {
        if (active) setError(String(e));
      });
    return () => {
      active = false;
    };
  }, [base]);
  useEffect(() => {
    onBusy(busy || dirty || ime.composing);
    return () => onBusy(false);
  }, [busy, dirty, ime.composing, onBusy]);
  const locked = busy || ime.composing;
  function edit(next: Profile) {
    pending.current = undefined;
    setProfile(next);
    setNotice("");
    setSnapshot(undefined);
  }
  function changeRule(index: number, change: Partial<Rule>) {
    edit({
      ...profile,
      rules: profile.rules.map((r, i) =>
        i === index ? { ...r, ...change } : r,
      ),
    });
  }
  async function act(task: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await task();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function save() {
    if (!state || ime.isComposing()) return;
    const packet = pending.current ?? {
      request_id: uid(),
      expected_revision: state.revision,
      profile,
    };
    pending.current = packet;
    const saved = await api<Version>(base, "PUT", packet);
    setState({
      ...state,
      revision: saved.revision,
      current: saved,
      history: [
        { id: saved.id, revision: saved.revision },
        ...state.history.filter((v) => v.id !== saved.id),
      ],
    });
    setBaseline(JSON.stringify(packet.profile));
    pending.current = undefined;
    setNotice(
      `第 ${saved.revision} 版写作要求已保存。新任务使用新要求，已有任务仍使用创建时的要求。`,
    );
  }
  return (
    <section className="studio-panel" {...ime.handlers}>
      <h2>写作规则</h2>
      <p>
        按作品和任务选择要求。通用建议允许例外；都市高武的开篇节奏不会套用到其他题材。
      </p>
      {error && (
        <p role="alert">
          {error}{" "}
          当前输入仍保留；保存失败可原样重试。若版本冲突，先刷新版本信息再比较。
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
      {!state ? (
        <p>正在读取规则版本…</p>
      ) : (
        <>
          <p>
            {dirty
              ? "规则尚未保存，请保存或放弃修改后离开。"
              : `当前规则版本：${state.revision || "尚未启用"}`}
          </p>
          <fieldset disabled={busy}>
            <legend>作品范围</legend>
            <label>
              作品题材
              <input
                value={profile.genre}
                maxLength={100}
                onChange={(e) =>
                  edit({
                    ...profile,
                    genre: e.target.value,
                    urban_opening:
                      e.target.value === "都市高武" && profile.urban_opening,
                  })
                }
              />
            </label>
            <label>
              正文人称
              <select
                value={profile.narrative_person}
                onChange={(e) =>
                  edit({
                    ...profile,
                    narrative_person: e.target
                      .value as Profile["narrative_person"],
                  })
                }
              >
                <option value="third">第三人称</option>
                <option value="first">第一人称</option>
              </select>
            </label>
            <label>
              <input
                type="checkbox"
                checked={profile.urban_opening}
                disabled={profile.genre !== "都市高武" || locked}
                onChange={(e) =>
                  edit({ ...profile, urban_opening: e.target.checked })
                }
              />
              启用都市高武首章开篇建议
            </label>
            <p>
              约五百个可见非空白字符内呈现阶段目标。标点计入，章名不计；这是检查范围，不是自动删改标准。
            </p>
          </fieldset>
          <details>
            <summary>通用原则与来源</summary>
            {state.common.map((r) => (
              <article key={r.key}>
                <p>{r.instruction}</p>
                <p>可保留：{r.exception}</p>
                <small>来源：{r.source}</small>
              </article>
            ))}
          </details>
          <h3>作品自定义要求</h3>
          {profile.rules.map((rule, index) => (
            <fieldset key={rule.key} disabled={busy}>
              <legend>要求 {index + 1}</legend>
              <label>
                要求内容
                <textarea
                  value={rule.instruction}
                  maxLength={1000}
                  onChange={(e) =>
                    changeRule(index, { instruction: e.target.value })
                  }
                />
              </label>
              <label>
                要求程度
                <select
                  value={rule.mode}
                  onChange={(e) =>
                    changeRule(index, { mode: e.target.value as Rule["mode"] })
                  }
                >
                  <option value="prefer">建议</option>
                  <option value="require">必须</option>
                  <option value="avoid">禁止</option>
                </select>
              </label>
              <div>
                {stages.map(([key, label]) => (
                  <label key={key}>
                    <input
                      type="checkbox"
                      checked={rule.stages.includes(key)}
                      disabled={locked}
                      onChange={(e) =>
                        changeRule(index, {
                          stages: e.target.checked
                            ? [...rule.stages, key]
                            : rule.stages.filter((s) => s !== key),
                        })
                      }
                    />
                    {label}
                  </label>
                ))}
              </div>
              <label>
                <input
                  type="checkbox"
                  checked={rule.opening_only}
                  disabled={locked}
                  onChange={(e) =>
                    changeRule(index, { opening_only: e.target.checked })
                  }
                />
                只用于首章开篇
              </label>
              <label>
                允许的例外
                <textarea
                  value={rule.exception}
                  maxLength={1000}
                  onChange={(e) =>
                    changeRule(index, { exception: e.target.value })
                  }
                />
              </label>
              <label>
                要求来源
                <input
                  value={rule.source}
                  maxLength={500}
                  onChange={(e) =>
                    changeRule(index, { source: e.target.value })
                  }
                />
              </label>
              <button
                disabled={locked}
                onClick={() =>
                  edit({
                    ...profile,
                    rules: profile.rules.filter((_, i) => i !== index),
                  })
                }
              >
                从本次编辑移除要求 {index + 1}
              </button>
            </fieldset>
          ))}
          <button
            disabled={locked || profile.rules.length >= 32}
            onClick={() =>
              edit({
                ...profile,
                rules: [
                  ...profile.rules,
                  {
                    key: `rule_${uid()}`,
                    instruction: "",
                    mode: "prefer",
                    stages: ["draft", "review", "revision"],
                    genres: [],
                    opening_only: false,
                    exception: "",
                    source: "作者自定义",
                  },
                ],
              })
            }
          >
            添加要求
          </button>
          <button
            disabled={
              locked ||
              !profile.genre.trim() ||
              profile.rules.some(
                (r) =>
                  !r.instruction.trim() || !r.source.trim() || !r.stages.length,
              )
            }
            onClick={() => void act(save)}
          >
            保存规则新版本
          </button>
          <button
            disabled={locked || !dirty}
            onClick={() => {
              setProfile(JSON.parse(baseline) as Profile);
              pending.current = undefined;
              setNotice("已放弃本次未保存的规则编辑。");
            }}
          >
            放弃本次修改
          </button>
          <button
            disabled={locked}
            onClick={() =>
              void act(async () => {
                const current = await api<State>(base);
                setState(current);
                setNotice(
                  "已刷新版本信息，当前编辑内容保留。请比较后另存新版本。",
                );
                pending.current = undefined;
              })
            }
          >
            刷新版本信息（保留输入）
          </button>
          <h3>查看实际作用范围</h3>
          <label>
            任务
            <select
              value={stage}
              disabled={locked}
              onChange={(e) => {
                setStage(e.target.value as Stage);
                setSnapshot(undefined);
              }}
            >
              {stages.map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            章节位置
            <input
              type="number"
              min={1}
              value={position}
              disabled={locked}
              onChange={(e) => {
                setPosition(Number(e.target.value));
                setSnapshot(undefined);
              }}
            />
          </label>
          <button
            disabled={
              locked ||
              dirty ||
              !state.current ||
              !Number.isInteger(position) ||
              position < 1
            }
            onClick={() =>
              void act(async () => {
                const result = await api<{ snapshot: Snapshot | null }>(
                  `${base}/resolve`,
                  "POST",
                  {
                    stage,
                    chapter_position: position,
                    version_id: state.current?.id,
                  },
                );
                setSnapshot(result.snapshot);
              })
            }
          >
            查看已保存规则的适用结果
          </button>
          {snapshot && (
            <div>
              <h4>本次采用</h4>
              {snapshot.included.map((r) => (
                <p key={`${r.level}:${r.key}`}>
                  {r.instruction} {r.exception}
                </p>
              ))}
              <h4>未采用</h4>
              {snapshot.excluded.map((r) => (
                <p key={r.key}>
                  {r.instruction}：{r.reason}
                </p>
              ))}
              {snapshot.conflicts.map((c, i) => (
                <p role="alert" key={i}>
                  {c.reason}
                </p>
              ))}
              <p>程序只标出可明确判断的冲突，语义冲突仍需作者判断。</p>
            </div>
          )}
          <h3>历史版本</h3>
          {state.history.map((v) => (
            <button
              key={v.id}
              disabled={locked || dirty}
              onClick={() =>
                void act(async () => {
                  const old = await api<Version>(`${base}/versions/${v.id}`);
                  edit(old.profile);
                  setNotice(
                    `已载入历史版本 ${old.revision}，保存会形成新版本，不覆盖历史。`,
                  );
                })
              }
            >
              载入版本 {v.revision}
            </button>
          ))}
        </>
      )}
    </section>
  );
}
