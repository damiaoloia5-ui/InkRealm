import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { uid } from "./studio";
export type HotspotChoice = {
  ids: string[];
  story_year: number;
  genre: string;
  selection_reason: string;
};
type Content = {
  title: string;
  kind: string;
  observation: string;
  occurred_on: string | null;
  expires_at: number;
  verification: string;
  verification_note: string;
  sources: { name: string; url: string; excerpt: string }[];
  era_from: number;
  era_to: number;
  genres: string[];
  adaptation_note: string;
  remote_processing_allowed: boolean;
};
type Item = {
  id: string;
  content: Content;
  active: boolean;
  inactive_reason: string | null;
};
type Listing = { total: number; offset: number; items: Item[] };
function useHotspots(base: string) {
  const [listing, setListing] = useState<Listing>({
    total: 0,
    offset: 0,
    items: [],
  });
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    void api<Listing>(base + "/hotspots")
      .then((v) => {
        if (active) setListing(v);
      })
      .catch((e) => {
        if (active) setError(String(e));
      });
    return () => {
      active = false;
    };
  }, [base]);
  async function refresh(offset = listing.offset) {
    try {
      setListing(await api(base + "/hotspots?offset=" + offset));
      setError("");
    } catch (e) {
      setError(String(e));
    }
  }
  return { listing, error, setError, refresh };
}
function Pages({
  listing,
  refresh,
}: {
  listing: Listing;
  refresh: (offset: number) => Promise<void>;
}) {
  return (
    <>
      <button
        disabled={!listing.offset}
        onClick={() => void refresh(Math.max(0, listing.offset - 20))}
      >
        前页热点
      </button>
      <button
        disabled={listing.offset + 20 >= listing.total}
        onClick={() => void refresh(listing.offset + 20)}
      >
        后页热点
      </button>
    </>
  );
}

export function StudioHotspotChoice({
  base,
  value,
  onChange,
}: {
  base: string;
  value: HotspotChoice | null;
  onChange: (v: HotspotChoice | null) => void;
}) {
  const { listing, error, refresh } = useHotspots(base);
  const current = value ?? {
    ids: [],
    story_year: new Date().getFullYear(),
    genre: "都市",
    selection_reason: "",
  };
  return (
    <details className="studio-wide">
      <summary>为本场选择热点素材（可选）</summary>
      <p>
        最多三条，仅在题材和年代匹配时参考；不加入本书事实或人物所知。作者核对声明不等于独立事实核查。
      </p>
      {error && <PlainError error={error} />}
      <button onClick={() => onChange(null)}>本场不使用热点素材</button>
      <button onClick={() => void refresh()}>刷新热点素材</button>
      {listing.items.map((item) => (
        <label className="studio-card" key={item.id}>
          <input
            type="checkbox"
            checked={current.ids.includes(item.id)}
            disabled={
              !item.active ||
              !item.content.remote_processing_allowed ||
              (current.ids.length >= 3 && !current.ids.includes(item.id))
            }
            onChange={(e) =>
              onChange({
                ...current,
                ids: e.target.checked
                  ? [...current.ids, item.id]
                  : current.ids.filter((id) => id !== item.id),
              })
            }
          />
          引用热点：{item.content.title}
          <p>
            {item.inactive_reason ?? "作者已核对"} · {item.content.era_from}—
            {item.content.era_to} · {item.content.genres.join("、")}
          </p>
          <p>{item.content.adaptation_note}</p>
        </label>
      ))}
      {!listing.total && <p>尚无素材，可在“作品资料”保存带来源的候选。</p>}
      {listing.total > 20 && <Pages listing={listing} refresh={refresh} />}
      {value && (
        <>
          <p>已选 {value.ids.length}/3 条（含其他页所选版本）</p>
          <label>
            本场故事公历年份
            <input
              type="number"
              min={1}
              max={9999}
              value={value.story_year}
              onChange={(e) =>
                onChange({ ...value, story_year: Number(e.target.value) })
              }
            />
          </label>
          <label>
            本场热点适用题材
            <input
              maxLength={200}
              value={value.genre}
              onChange={(e) => onChange({ ...value, genre: e.target.value })}
            />
          </label>
          <label>
            使用热点的场景理由
            <textarea
              maxLength={4000}
              value={value.selection_reason}
              onChange={(e) =>
                onChange({ ...value, selection_reason: e.target.value })
              }
            />
          </label>
        </>
      )}
    </details>
  );
}

export default function StudioHotspots({
  base,
  disabled,
  onBusy,
}: {
  base: string;
  disabled: boolean;
  onBusy: (v: boolean) => void;
}) {
  const { listing, error, setError, refresh } = useHotspots(base);
  const year = new Date().getFullYear();
  const [content, setContent] = useState<Content>({
    title: "",
    kind: "event",
    observation: "",
    occurred_on: null,
    expires_at: Math.floor(Date.now() / 1000) + 7 * 86400,
    verification: "unverified",
    verification_note: "尚待核对",
    sources: [{ name: "", url: "", excerpt: "" }],
    era_from: year,
    era_to: year,
    genres: ["都市"],
    adaptation_note: "",
    remote_processing_allowed: false,
  });
  const [confirmed, setConfirmed] = useState(false);
  const [notice, setNotice] = useState("");
  const [target, setTarget] = useState<Item>();
  const [reason, setReason] = useState("");
  const [withdrawConfirmed, setWithdrawConfirmed] = useState(false);
  const ids = useRef(new Map<string, string>());
  function requestId(key: string) {
    if (!ids.current.has(key)) ids.current.set(key, uid());
    return ids.current.get(key)!;
  }
  async function act(work: () => Promise<void>) {
    onBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(String(e));
    } finally {
      onBusy(false);
    }
  }
  return (
    <details className="studio-review">
      <summary>热点与热梗素材</summary>
      <p>
        保存你提供的链接、摘录和核实说明；应用不会自动访问链接或宣称已经查证。未核实、过期、撤回或年代不匹配的素材不能用于生成。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset
        disabled={disabled}
        className="studio-form-grid"
        onChange={() => setConfirmed(false)}
      >
        <label>
          热点标题
          <input
            maxLength={200}
            value={content.title}
            onChange={(e) => setContent({ ...content, title: e.target.value })}
          />
        </label>
        <label>
          素材类型
          <select
            value={content.kind}
            onChange={(e) => setContent({ ...content, kind: e.target.value })}
          >
            <option value="event">社会事件</option>
            <option value="meme">热梗或用语</option>
          </select>
        </label>
        <label>
          素材观察
          <textarea
            maxLength={4000}
            value={content.observation}
            onChange={(e) =>
              setContent({ ...content, observation: e.target.value })
            }
          />
        </label>
        <label>
          发生或观察日期
          <input
            type="date"
            value={content.occurred_on ?? ""}
            onChange={(e) =>
              setContent({ ...content, occurred_on: e.target.value || null })
            }
          />
        </label>
        <label>
          素材失效日期
          <input
            type="date"
            value={new Date(content.expires_at * 1000).toLocaleDateString(
              "en-CA",
            )}
            onChange={(e) => {
              if (e.target.value)
                setContent({
                  ...content,
                  expires_at: Math.floor(
                    new Date(e.target.value + "T23:59:59").getTime() / 1000,
                  ),
                });
            }}
          />
        </label>
        {(["name", "url", "excerpt"] as const).map((key) => (
          <label key={key}>
            {{ name: "来源名称", url: "来源链接", excerpt: "来源摘录" }[key]}
            <textarea
              maxLength={key === "excerpt" ? 1000 : 2000}
              value={content.sources[0][key]}
              onChange={(e) =>
                setContent({
                  ...content,
                  sources: [{ ...content.sources[0], [key]: e.target.value }],
                })
              }
            />
          </label>
        ))}
        <label>
          核实状态
          <select
            value={content.verification}
            onChange={(e) =>
              setContent({ ...content, verification: e.target.value })
            }
          >
            <option value="unverified">尚未核实</option>
            <option value="author_reviewed">作者已核对来源</option>
          </select>
        </label>
        <label>
          核实说明
          <textarea
            maxLength={4000}
            value={content.verification_note}
            onChange={(e) =>
              setContent({ ...content, verification_note: e.target.value })
            }
          />
        </label>
        <label>
          适用年代起年
          <input
            type="number"
            min={1}
            max={9999}
            value={content.era_from}
            onChange={(e) =>
              setContent({ ...content, era_from: Number(e.target.value) })
            }
          />
        </label>
        <label>
          适用年代止年
          <input
            type="number"
            min={1}
            max={9999}
            value={content.era_to}
            onChange={(e) =>
              setContent({ ...content, era_to: Number(e.target.value) })
            }
          />
        </label>
        <label>
          适用题材（逗号分隔）
          <input
            maxLength={2000}
            value={content.genres.join(",")}
            onChange={(e) =>
              setContent({
                ...content,
                genres: e.target.value.split(/[,，]/).map((v) => v.trim()),
              })
            }
          />
        </label>
        <label>
          使用边界与不适用情境
          <textarea
            maxLength={4000}
            value={content.adaptation_note}
            onChange={(e) =>
              setContent({ ...content, adaptation_note: e.target.value })
            }
          />
        </label>
        <label>
          <input
            type="checkbox"
            checked={content.remote_processing_allowed}
            onChange={(e) =>
              setContent({
                ...content,
                remote_processing_allowed: e.target.checked,
              })
            }
          />
          允许将此素材发送给所选模型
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
          确认保存来源、核实说明与适用范围
        </label>
        <button
          disabled={!confirmed}
          onClick={() =>
            void act(async () => {
              await api(base + "/hotspots", "POST", {
                request_id: requestId(JSON.stringify(content)),
                content,
                confirmed: true,
              });
              setConfirmed(false);
              await refresh(0);
              setNotice("热点素材已保存，原文与正式稿未改动。");
            })
          }
        >
          保存热点素材版本
        </button>
      </fieldset>
      <button disabled={disabled} onClick={() => void refresh()}>
        刷新已存热点
      </button>
      {listing.items.map((item) => (
        <details key={item.id}>
          <summary>
            {item.content.title} · {item.inactive_reason ?? "作者已核对"}
          </summary>
          <p>{item.content.observation}</p>
          <p>核实说明：{item.content.verification_note}</p>
          <p>{item.content.adaptation_note}</p>
          {item.content.sources.map((source, i) => (
            <div key={i}>
              <a href={source.url} target="_blank" rel="noreferrer">
                {source.name}
              </a>
              <pre>{source.excerpt}</pre>
            </div>
          ))}
          <button
            disabled={disabled}
            onClick={() => {
              setTarget(item);
              setReason("");
              setWithdrawConfirmed(false);
            }}
          >
            撤回热点 {item.content.title}
          </button>
        </details>
      ))}
      {listing.total > 20 && <Pages listing={listing} refresh={refresh} />}
      {target && (
        <fieldset disabled={disabled}>
          <p>撤回 {target.content.title}，历史内容保留。</p>
          <label>
            热点撤回原因
            <input
              value={reason}
              maxLength={4000}
              onChange={(e) => {
                setReason(e.target.value);
                setWithdrawConfirmed(false);
              }}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={withdrawConfirmed}
              onChange={(e) => setWithdrawConfirmed(e.target.checked)}
            />
            确认撤回当前热点版本
          </label>
          <button
            disabled={!withdrawConfirmed || !reason.trim()}
            onClick={() =>
              void act(async () => {
                await api(
                  base + "/hotspots/" + target.id + "/withdraw",
                  "POST",
                  {
                    request_id: requestId(target.id + reason),
                    reason,
                    confirmed: true,
                  },
                );
                setTarget(undefined);
                await refresh();
              })
            }
          >
            确认撤回热点
          </button>
        </fieldset>
      )}
    </details>
  );
}
