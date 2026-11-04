import PlainError from "./PlainError";
import StudioKnowledgeSearch from "./StudioKnowledgeSearch";
import { useEffect, useState } from "react";
import { api } from "./api";
export type ResearchChoice = {
  release_id: string;
  case_ids: string[];
  selection_reason: string;
  detail_level?: "full" | "mechanism";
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
    applicable_context: string[];
    observation: string;
    interpretation: string;
    unknowns: string[];
    evidence: {
      exact_quote: string;
      chapter_id: string;
      start: number;
      end: number;
    }[];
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
  const [preview, setPreview] = useState<{
    characters: number;
    full_characters: number;
    case_count: number;
  }>();
  const [previewError, setPreviewError] = useState("");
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
  const previewKey = JSON.stringify(value);
  useEffect(() => {
    let stopped = false;
    setPreview(undefined);
    setPreviewError("");
    const choice = JSON.parse(previewKey) as ResearchChoice | null;
    if (!choice || !choice.case_ids.length || !choice.selection_reason.trim())
      return;
    const timer = setTimeout(() => {
      void api<{
        characters: number;
        full_characters: number;
        case_count: number;
      }>(`${base}/knowledge/preview`, "POST", choice)
        .then((v) => {
          if (!stopped) setPreview(v);
        })
        .catch((e) => {
          if (!stopped) setPreviewError(String(e));
        });
    }, 300);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [base, previewKey]);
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
      <summary>参考已学写法（可选）</summary>
      <p>
        仅选与本场有关的方法和反例，最多三条。外部人物、引文和情节不是本书事实；当前任务固定所选版本。
      </p>
      {error && <PlainError error={error} />}
      <StudioKnowledgeSearch
        key={base}
        base={base}
        onChoose={(item) => {
          setDetail(undefined);
          onChange({
            release_id: item.release_id,
            case_ids: [item.case_id],
            selection_reason:
              "参考这条写法的适用条件，为当前场景重新设计人物行动和后果。",
            detail_level: "mechanism",
          });
        }}
      />
      <button
        onClick={() => {
          onChange(null);
          setDetail(undefined);
        }}
      >
        本场不使用研究案例
      </button>
      <details>
        <summary>按收录记录选择</summary>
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
              onChange({
                release_id: r.id,
                case_ids: [],
                selection_reason: "",
                detail_level: "mechanism",
              });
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
      </details>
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
              <p>适用条件：{c.applicable_context.join("；")}</p>
              <details>
                <summary>查看原文依据与分析</summary>
                <p>原文观察：{c.observation}</p>
                <p>解释：{c.interpretation}</p>
                {c.unknowns.map((text, i) => (
                  <p key={i}>待核实：{text}</p>
                ))}
                {c.evidence.map((e, i) => (
                  <blockquote key={i}>
                    {e.exact_quote}
                    <small>
                      章节 {e.chapter_id} · 字符 {e.start}–{e.end}
                    </small>
                  </blockquote>
                ))}
              </details>
            </div>
          ))}
          <label>
            <input
              type="checkbox"
              checked={value.detail_level === "mechanism"}
              onChange={(e) =>
                onChange({
                  ...value,
                  detail_level: e.target.checked ? "mechanism" : "full",
                })
              }
            />
            仅引用写法、适用条件和反例，原文留在本地供核对
          </label>
          {previewError && <PlainError error={previewError} />}
          {preview && (
            <p role="status">
              复用 {preview.case_count} 条已审核写法，材料约{" "}
              {preview.characters} 字符（完整依据为 {preview.full_characters}{" "}
              字符）。这是本地预览，未调用模型；字符数不等于计费 token。
            </p>
          )}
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
