import { useEffect, useState } from "react";
import { api } from "./api";
import { formatManuscript, safeFileName } from "./authorTools";
import { saveLocalFile } from "./localFiles";
import { studioBase, uid, type ChapterState, type StudioState } from "./studio";
import { readablePlan, type PlanListing } from "./planning";
import PlainError from "./PlainError";

type Part = { name: string; text: string };
export default function StudioSubmission({
  state,
  onBusy,
}: {
  state: StudioState;
  onBusy: (v: boolean) => void;
}) {
  const [first, setFirst] = useState(state.chapters[0]?.id ?? "");
  const [last, setLast] = useState(state.chapters[0]?.id ?? "");
  const [indent, setIndent] = useState(true);
  const [split, setSplit] = useState(false);
  const [extras, setExtras] = useState(true);
  const [parts, setParts] = useState<Part[]>([]);
  const [selected, setSelected] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [saved, setSaved] = useState(0);
  const [requests, setRequests] = useState<string[]>([]);
  useEffect(() => {
    onBusy(busy);
    return () => onBusy(false);
  }, [busy, onBusy]);
  function invalidate() {
    setParts([]);
    setRequests([]);
    setSaved(0);
    setNotice("");
  }
  async function preview() {
    setBusy(true);
    setError("");
    invalidate();
    try {
      const base = studioBase(state.project);
      const before = await api<StudioState>(`${base}/state`);
      const start = before.chapters.findIndex((c) => c.id === first),
        end = before.chapters.findIndex((c) => c.id === last);
      if (start < 0 || end < start || end - start >= 50)
        throw new Error("请选择顺序正确、最多 50 章的范围。可分批整理长篇。");
      const material: Part[] = [],
        sources: string[] = [];
      let size = 0;
      for (const chapter of before.chapters.slice(start, end + 1)) {
        const path = `${base}/chapters/${chapter.id}`;
        const detail = await api<ChapterState>(path);
        const version = detail.acceptance.current_version;
        if (!version)
          throw new Error(
            `「${chapter.title}」还没有正式稿。请先确认正文，或调整章节范围。`,
          );
        const text = (
          await api<{ content: string }>(`${path}/versions/${version}`)
        ).content;
        size += text.length;
        if (size > 1000000)
          throw new Error("本批正文超过一百万字，请缩小范围。");
        material.push({
          name: `${String(chapter.position).padStart(4, "0")}-${safeFileName(chapter.title)}.txt`,
          text: `${chapter.title}\n\n${formatManuscript(text, indent)}`,
        });
        sources.push(
          `${chapter.position} · ${chapter.title} · 版本 ${version}`,
        );
      }
      const extra: Part[] = [];
      if (extras) {
        const copies = await api<{
          selected: {
            title: {
              candidate: { content: string };
              basis_current: boolean;
            } | null;
            synopsis: {
              candidate: { content: string };
              basis_current: boolean;
            } | null;
          };
        }>(`${base}/book-copy`);
        const plan = await api<PlanListing>(
          `/workspace/projects/${state.project.id}/branches/${state.project.branch_id}/plans`,
        );
        const name = copies.selected.title,
          synopsis = copies.selected.synopsis;
        if (
          (name && !name.basis_current) ||
          (synopsis && !synopsis.basis_current)
        )
          throw new Error(
            "已选书名或简介的故事依据发生变化，请先到“书名与简介”核对后再整理。",
          );
        extra.push({
          name: "作品介绍.txt",
          text: `${name?.candidate.content ?? state.project.title}\n\n${synopsis?.candidate.content ?? "尚未选用简介，请在投稿前补充。"}`,
        });
        if (plan.state.selected)
          extra.push({
            name: "故事大纲.txt",
            text: readablePlan(plan.state.selected.content),
          });
      }
      const after = await api<StudioState>(`${base}/state`);
      if (
        before.readiness.manuscript_revision !==
          after.readiness.manuscript_revision ||
        JSON.stringify(before.chapters) !== JSON.stringify(after.chapters)
      )
        throw new Error("整理期间正文或目录发生变化，请重新预览。");
      extra.push({
        name: "整理记录.txt",
        text: `作品：${state.project.title}\n整理时间：${new Date().toLocaleString()}\n范围：所选正式稿，未改写原文。\n排版：${indent ? "段首缩进" : "不缩进"}\n\n${sources.join("\n")}`,
      });
      setParts([
        ...(split
          ? material
          : [
              {
                name: `${safeFileName(state.project.title)}-正文.txt`,
                text: material.map((p) => p.text).join("\n\n\n"),
              },
            ]),
        ...extra,
      ]);
      setSelected(0);
      setRequests(
        Array.from({ length: material.length + extra.length + 1 }, () => uid()),
      );
      setNotice("预览已就绪。这里是固定版本的副本，请核对后保存。");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function save() {
    setBusy(true);
    setError("");
    let completed = saved;
    try {
      for (let i = saved; i < parts.length; i++) {
        await saveLocalFile(
          parts[i].name,
          new Blob([parts[i].text], { type: "text/plain;charset=utf-8" }),
          requests[i],
        );
        completed = i + 1;
        setSaved(completed);
      }
      setNotice(`已将 ${parts.length} 份文件加密保存到资料柜。`);
    } catch (e) {
      setError(
        `已保存 ${completed} 份。${String(e)} 可继续保存，已经成功的文件不会重复创建。`,
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="studio-panel author-tools">
      <h2>整理投稿</h2>
      <p>选择正式章节，预览后保存。不会修改原稿。</p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy}>
        <legend>正文范围</legend>
        <label>
          从哪章开始
          <select
            value={first}
            onChange={(e) => {
              setFirst(e.target.value);
              invalidate();
            }}
          >
            {state.chapters.map((c) => (
              <option key={c.id} value={c.id}>
                {c.position} · {c.title}
              </option>
            ))}
          </select>
        </label>
        <label>
          到哪章结束
          <select
            value={last}
            onChange={(e) => {
              setLast(e.target.value);
              invalidate();
            }}
          >
            {state.chapters.map((c) => (
              <option key={c.id} value={c.id}>
                {c.position} · {c.title}
              </option>
            ))}
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={indent}
            onChange={(e) => {
              setIndent(e.target.checked);
              invalidate();
            }}
          />
          段首缩进
        </label>
        <label>
          <input
            type="checkbox"
            checked={split}
            onChange={(e) => {
              setSplit(e.target.checked);
              invalidate();
            }}
          />
          每章单独保存
        </label>
        <label>
          <input
            type="checkbox"
            checked={extras}
            onChange={(e) => {
              setExtras(e.target.checked);
              invalidate();
            }}
          />
          附上已选简介和大纲
        </label>
        <button disabled={!first || !last} onClick={() => void preview()}>
          生成投稿预览
        </button>
      </fieldset>
      {parts.length > 0 && (
        <>
          <label>
            查看文件
            <select
              value={selected}
              onChange={(e) => setSelected(Number(e.target.value))}
            >
              {parts.map((p, i) => (
                <option key={p.name} value={i}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <pre className="author-preview">{parts[selected]?.text}</pre>
          <button
            disabled={busy || saved === parts.length}
            onClick={() => void save()}
          >
            {saved
              ? `继续保存（${saved}/${parts.length}）`
              : "整套保存到资料柜"}
          </button>
        </>
      )}
    </section>
  );
}
