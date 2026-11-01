import PlainError from "./PlainError";
import { useEffect, useState } from "react";
import { api } from "./api";
export type ResearchChoice = {
  release_id: string;
  case_ids: string[];
  selection_reason: string;
};
type Release = {
  id: string;
  active: boolean;
  inactive_reason: string | null;
  cases: {
    id: string;
    mechanism: string;
    genre_scope: string[];
    counterexample: string;
  }[];
};
type Listing = { total: number; offset: number; items: Release[] };
export default function StudioResearchChoice({
  base,
  value,
  onChange,
}: {
  base: string;
  value: ResearchChoice | null;
  onChange: (v: ResearchChoice | null) => void;
}) {
  const [list, setList] = useState<Listing>({ total: 0, offset: 0, items: [] });
  const [detail, setDetail] = useState<Release>();
  const [error, setError] = useState("");
  useEffect(() => {
    let stopped = false;
    void api<Listing>(`${base}/research-cases`)
      .then((v) => {
        if (!stopped) setList(v);
      })
      .catch((e) => {
        if (!stopped) setError(String(e));
      });
    return () => {
      stopped = true;
    };
  }, [base]);
  const selectedRelease = value?.release_id;
  useEffect(() => {
    if (!selectedRelease) return;
    let stopped = false;
    void api<Release>(`${base}/research-cases/${selectedRelease}`)
      .then((v) => {
        if (!stopped) setDetail(v);
      })
      .catch((e) => {
        if (!stopped) setError(String(e));
      });
    return () => {
      stopped = true;
    };
  }, [base, selectedRelease]);
  async function refresh(offset: number) {
    try {
      setList(await api<Listing>(`${base}/research-cases?offset=${offset}`));
      if (value)
        setDetail(
          await api<Release>(`${base}/research-cases/${value.release_id}`),
        );
      setError("");
    } catch (e) {
      setError(String(e));
    }
  }
  return (
    <details className="studio-wide">
      <summary>为本场选择研究案例（可选）</summary>
      <p>
        仅选与本场有关的方法和反例，最多三条。外部人物、引文和情节不是本书事实；当前任务固定所选版本。
      </p>
      {error && <PlainError error={error} />}
      <button
        onClick={() => {
          onChange(null);
          setDetail(undefined);
        }}
      >
        本场不使用研究案例
      </button>
      <button onClick={() => void refresh(list.offset)}>
        刷新可用案例版本
      </button>
      {!list.total && (
        <p>尚无作者接受的案例，可先到“作品资料”研究并回读选段。</p>
      )}
      {list.items.map((r) => (
        <button
          key={r.id}
          disabled={!r.active}
          onClick={() => {
            setDetail(r);
            onChange({ release_id: r.id, case_ids: [], selection_reason: "" });
          }}
        >
          选择案例版本 {r.id.slice(0, 8)} · {r.active ? "可用" : "已停用"}
        </button>
      ))}
      {list.total > 20 && (
        <>
          <button
            disabled={list.offset === 0}
            onClick={() => void refresh(Math.max(0, list.offset - 20))}
          >
            前页版本
          </button>
          <button
            disabled={list.offset + 20 >= list.total}
            onClick={() => void refresh(list.offset + 20)}
          >
            后页版本
          </button>
        </>
      )}
      {value && detail && detail.id === value.release_id && (
        <>
          <p>
            已固定版本 {value.release_id.slice(0, 8)}，选择{" "}
            {value.case_ids.length}/3 条。
          </p>
          {!detail.active && (
            <p role="alert">{detail.inactive_reason} 请重新选择。</p>
          )}
          {detail.cases.map((c) => (
            <div key={c.id} className="studio-card">
              <label>
                <input
                  type="checkbox"
                  checked={value.case_ids.includes(c.id)}
                  disabled={
                    !detail.active ||
                    (value.case_ids.length >= 3 &&
                      !value.case_ids.includes(c.id))
                  }
                  onChange={(e) =>
                    onChange({
                      ...value,
                      case_ids: e.target.checked
                        ? [...value.case_ids, c.id]
                        : value.case_ids.filter((id) => id !== c.id),
                    })
                  }
                />
                引用方法 {c.id}
              </label>
              <p>{c.mechanism}</p>
              <p>题材范围：{c.genre_scope.join("；")}</p>
              <p>反例：{c.counterexample}</p>
            </div>
          ))}
          <label>
            选择这些案例的场景理由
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
