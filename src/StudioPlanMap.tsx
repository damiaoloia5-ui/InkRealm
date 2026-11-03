import { useEffect, useState } from "react";
import { api } from "./api";
import {
  readablePlan,
  type PlanListing,
  type PlanVersion,
  type Project,
} from "./planning";
import { saveLocalFile } from "./localFiles";
import { safeFileName } from "./authorTools";
import PlainError from "./PlainError";

export default function StudioPlanMap({
  project,
  onPlanning,
  onBusy,
}: {
  project: Project;
  onPlanning: () => void;
  onBusy: (v: boolean) => void;
}) {
  const [listing, setListing] = useState<PlanListing>();
  const [plan, setPlan] = useState<PlanVersion>();
  const [view, setView] = useState("map");
  const [open, setOpen] = useState<string[]>([]);
  const [page, setPage] = useState<Record<string, number>>({});
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const base = `/workspace/projects/${project.id}/branches/${project.branch_id}/plans`;
  useEffect(() => {
    const controller = new AbortController();
    void api<PlanListing>(base, "GET", undefined, { signal: controller.signal })
      .then((value) => {
        if (!controller.signal.aborted) {
          setListing(value);
          setPlan(value.state.selected ?? undefined);
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(String(e));
      });
    return () => controller.abort();
  }, [base]);
  useEffect(() => {
    onBusy(busy);
    return () => onBusy(false);
  }, [busy, onBusy]);
  async function choose(id: string) {
    setBusy(true);
    setError("");
    try {
      setPlan(await api<PlanVersion>(`${base}/${id}`));
      setOpen([]);
      setPage({});
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function save() {
    if (!plan) return;
    setBusy(true);
    try {
      await saveLocalFile(
        `${safeFileName(plan.content.title)}-大纲视图.txt`,
        new Blob([readablePlan(plan.content)], {
          type: "text/plain;charset=utf-8",
        }),
      );
      setNotice("完整大纲已加密保存到资料柜。");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  const groups = plan
    ? [
        ...plan.content.arcs,
        ...(plan.content.chapters.some(
          (c) => !plan.content.arcs.some((a) => a.id === c.arc_id),
        )
          ? [
              {
                id: "unassigned",
                title: "未归入故事段落的章节",
                narrative: "",
                turning_points: [],
              },
            ]
          : []),
      ]
    : [];
  return (
    <section className="studio-panel author-tools">
      <h2>创作导图</h2>
      <p>点开故事段落查看章纲和场景；与规划室使用同一份大纲。</p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <div className="author-actions">
        <button disabled={busy} onClick={onPlanning}>
          去规划室编写大纲
        </button>
        <label>
          查看版本
          <select
            disabled={busy}
            value={plan?.id ?? ""}
            onChange={(e) => void choose(e.target.value)}
          >
            <option value="" disabled>
              选择已有大纲
            </option>
            {listing?.versions.map((v, i) => (
              <option key={v.id} value={v.id}>
                版本 {i + 1}
                {listing.state.version_id === v.id ? " · 已选用" : " · 备选"}
              </option>
            ))}
          </select>
        </label>
        <button aria-pressed={view === "map"} onClick={() => setView("map")}>
          树形导图
        </button>
        <button
          aria-pressed={view === "cards"}
          onClick={() => setView("cards")}
        >
          章节卡片
        </button>
      </div>
      {!plan && (
        <p>还没有选用的大纲。可以选择一个备选版本查看，或先到规划室创建。</p>
      )}
      {plan && (
        <>
          <h3>{plan.content.title}</h3>
          <p>
            {listing?.state.version_id === plan.id
              ? "正在查看已选用大纲"
              : "正在查看备选大纲，尚未选用"}
          </p>
          {plan.content.directions
            .filter((d) => d.id === plan.content.chosen_direction_id)
            .map((d) => (
              <div key={d.id} className="author-card">
                <strong>{d.title}</strong>
                <p>{d.central_conflict}</p>
                <small>{d.reader_promise}</small>
              </div>
            ))}
          <ul
            className={
              view === "map" ? "author-map" : "author-map author-map-cards"
            }
          >
            {groups.map((arc) => {
              const chapters = plan.content.chapters
                .filter((c) =>
                  arc.id === "unassigned"
                    ? !plan.content.arcs.some((a) => a.id === c.arc_id)
                    : c.arc_id === arc.id,
                )
                .sort((a, b) => a.position - b.position);
              const offset = page[arc.id] ?? 0;
              return (
                <li key={arc.id}>
                  <button
                    aria-expanded={open.includes(arc.id)}
                    onClick={() =>
                      setOpen(
                        open.includes(arc.id)
                          ? open.filter((id) => id !== arc.id)
                          : [...open, arc.id],
                      )
                    }
                  >
                    {arc.title} · {chapters.length} 章
                  </button>
                  {open.includes(arc.id) && (
                    <>
                      <p>{arc.narrative}</p>
                      <ul className="author-map">
                        {chapters.slice(offset, offset + 30).map((chapter) => (
                          <li key={chapter.id}>
                            <details>
                              <summary>
                                第 {chapter.position} 章 · {chapter.title}
                              </summary>
                              <p>{chapter.narrative}</p>
                              <ol>
                                {chapter.scene_beats.map((beat, i) => (
                                  <li key={i}>{beat}</li>
                                ))}
                              </ol>
                            </details>
                          </li>
                        ))}
                      </ul>
                      <div className="author-actions">
                        <button
                          disabled={!offset}
                          onClick={() =>
                            setPage({
                              ...page,
                              [arc.id]: Math.max(0, offset - 30),
                            })
                          }
                        >
                          前面章节
                        </button>
                        <button
                          disabled={offset + 30 >= chapters.length}
                          onClick={() =>
                            setPage({ ...page, [arc.id]: offset + 30 })
                          }
                        >
                          后面章节
                        </button>
                      </div>
                    </>
                  )}
                </li>
              );
            })}
          </ul>
          <button disabled={busy} onClick={() => void save()}>
            保存完整大纲副本
          </button>
        </>
      )}
    </section>
  );
}
