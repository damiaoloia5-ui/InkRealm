import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { safeFileName, useWorksheet } from "./authorTools";
import { saveLocalFile } from "./localFiles";
import { studioBase, type StudioState } from "./studio";
import PlainError from "./PlainError";
import StudioImageGenerator from "./StudioImageGenerator";

type Design = {
  title: string;
  author: string;
  blurb: string;
  palette: string;
  format: "cover" | "poster";
  background: string;
};
const palettes: Record<string, [string, string, string]> = {
  jade: ["#132e2b", "#32675b", "#f6e7ba"],
  night: ["#172338", "#425c82", "#edf4ff"],
  plum: ["#351d2c", "#75465e", "#ffe9d8"],
};
function lines(ctx: CanvasRenderingContext2D, value: string, width: number) {
  const rows: string[] = [];
  let line = "";
  for (const char of Array.from(value)) {
    if (char === "\n") {
      rows.push(line);
      line = "";
      continue;
    }
    if (line && ctx.measureText(line + char).width > width) {
      rows.push(line);
      line = char;
    } else line += char;
  }
  if (line) rows.push(line);
  return rows;
}
export default function StudioDesign({
  state,
  onBusy,
}: {
  state: StudioState;
  onBusy: (v: boolean) => void;
}) {
  const [sheetBusy, setSheetBusy] = useState(false);
  const [imageBusy, setImageBusy] = useState(false);
  const sheet = useWorksheet<Design>(
    studioBase(state.project),
    "design",
    {
      title: state.project.title.slice(0, 40),
      author: "",
      blurb: "",
      palette: "jade",
      format: "cover",
      background: "",
    },
    setSheetBusy,
  );
  const canvas = useRef<HTMLCanvasElement>(null);
  const [background, setBackground] = useState<HTMLImageElement>();
  const [busy, setBusy] = useState(false);
  const [backgroundReady, setBackgroundReady] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const design = sheet.value;
  useEffect(() => {
    onBusy(busy || imageBusy || sheetBusy);
    return () => onBusy(false);
  }, [busy, imageBusy, sheetBusy, onBusy]);
  useEffect(() => {
    let stopped = false;
    setBackground(undefined);
    setBackgroundReady("");
    if (design.background)
      void api<{ mime: string; content: string }>(
        `/storage/exports/${design.background}`,
      )
        .then((value) => {
          if (!["image/png", "image/jpeg"].includes(value.mime))
            throw new Error("背景图格式不受支持。");
          const image = new Image();
          image.onload = () => {
            if (!stopped) {
              setBackground(image);
              setBackgroundReady(design.background);
            }
          };
          image.onerror = () => {
            if (!stopped) setError("背景图无法读取，请重新选择图片。");
          };
          image.src = `data:${value.mime};base64,${value.content}`;
        })
        .catch((e) => {
          if (!stopped) setError(String(e));
        });
    return () => {
      stopped = true;
    };
  }, [design.background]);
  useEffect(() => {
    const target = canvas.current;
    if (!target) return;
    const ctx = target.getContext("2d");
    if (!ctx) return;
    const width = design.format === "poster" ? 900 : 600,
      height = design.format === "poster" ? 1200 : 900;
    target.width = width;
    target.height = height;
    const colors = palettes[design.palette] ?? palettes.jade;
    const gradient = ctx.createLinearGradient(0, 0, width, height);
    gradient.addColorStop(0, colors[0]);
    gradient.addColorStop(1, colors[1]);
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, width, height);
    if (background) {
      const scale = Math.max(
        width / background.width,
        height / background.height,
      );
      ctx.drawImage(
        background,
        (width - background.width * scale) / 2,
        (height - background.height * scale) / 2,
        background.width * scale,
        background.height * scale,
      );
      ctx.fillStyle = "rgba(0,0,0,.62)";
      ctx.fillRect(0, 0, width, height);
    } else {
      ctx.strokeStyle = colors[2] + "28";
      ctx.lineWidth = 1;
      for (let i = 0; i < 12; i++) {
        ctx.beginPath();
        ctx.arc(width * 0.7, height * 0.65, 60 + i * 25, 0, Math.PI * 2);
        ctx.stroke();
      }
    }
    ctx.strokeStyle = colors[2] + "88";
    ctx.strokeRect(28, 28, width - 56, height - 56);
    ctx.fillStyle = colors[2];
    ctx.textAlign = "center";
    ctx.font = "18px 'Microsoft YaHei', sans-serif";
    ctx.fillText(
      design.format === "poster" ? "新 作 · 敬 请 阅 读" : "长 篇 小 说",
      width / 2,
      105,
    );
    let size = design.format === "poster" ? 64 : 52;
    ctx.font = `bold ${size}px 'Microsoft YaHei', sans-serif`;
    let titleRows = lines(ctx, design.title, width - 110);
    while (titleRows.length > 4 && size > 24) {
      size -= 2;
      ctx.font = `bold ${size}px 'Microsoft YaHei', sans-serif`;
      titleRows = lines(ctx, design.title, width - 110);
    }
    titleRows.forEach((line, i) =>
      ctx.fillText(line, width / 2, 220 + i * (size + 20)),
    );
    ctx.font = "22px 'Microsoft YaHei', sans-serif";
    const y = 250 + titleRows.length * (size + 20);
    const body = lines(ctx, design.blurb, width - 130);
    // Input limit plus wrapping is checked below before export; never silently crop text.
    body.forEach((line, i) => ctx.fillText(line, width / 2, y + i * 35));
    ctx.font = "24px 'Microsoft YaHei', sans-serif";
    ctx.fillText(
      design.author ? `${design.author} 著` : "",
      width / 2,
      height - 80,
      width - 110,
    );
  }, [design, background]);
  async function loadCopy() {
    setBusy(true);
    setError("");
    try {
      const value = await api<{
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
      }>(`${studioBase(state.project)}/book-copy`);
      const title = value.selected.title,
        synopsis = value.selected.synopsis;
      if (!title && !synopsis)
        throw new Error("还没有选用书名或简介，请先到“书名与简介”选用一版。");
      if (
        (title && !title.basis_current) ||
        (synopsis && !synopsis.basis_current)
      )
        throw new Error("书名或简介依据已变化，请先核对。");
      if (
        (title?.candidate.content.length ?? 0) > 40 ||
        (synopsis?.candidate.content.length ?? 0) > 280
      )
        throw new Error(
          "已选文案较长，请手动填写适合封面或海报的短版；未截断原文。",
        );
      sheet.change({
        ...design,
        title: title?.candidate.content ?? design.title,
        blurb: synopsis?.candidate.content ?? design.blurb,
      });
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function upload(file?: File) {
    if (!file) return;
    setBusy(true);
    setError("");
    try {
      if (
        !["image/png", "image/jpeg"].includes(file.type) ||
        file.size > 4 * 1024 * 1024
      )
        throw new Error("请选择不超过 4 MB 的 PNG 或 JPG 图片。");
      const bitmap = await createImageBitmap(file);
      const valid = bitmap.width <= 4096 && bitmap.height <= 4096;
      bitmap.close();
      if (!valid) throw new Error("图片边长不能超过 4096 像素，请先缩小图片。");
      const saved = await saveLocalFile(safeFileName(file.name), file);
      sheet.change({ ...design, background: saved.id });
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function saveImage() {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const target = canvas.current,
        ctx = target?.getContext("2d");
      if (!target || !ctx) throw new Error("当前窗口不能生成图片。");
      // Conservative bound reserves room for the longest permitted title and byline.
      ctx.font = "22px 'Microsoft YaHei', sans-serif";
      if (
        lines(ctx, design.blurb, target.width - 130).length >
        (design.format === "poster" ? 12 : 6)
      )
        throw new Error("简介在当前尺寸下放不下，请精简或改用海报尺寸。");
      const blob = await new Promise<Blob>((resolve, reject) =>
        target.toBlob(
          (value) =>
            value ? resolve(value) : reject(new Error("图片生成失败。")),
          "image/png",
        ),
      );
      await saveLocalFile(
        `${safeFileName(design.title)}-${design.format === "cover" ? "封面" : "海报"}.png`,
        blob,
      );
      setNotice("图片已加密保存，可在资料柜预览。");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="studio-panel author-tools" {...sheet.handlers}>
      <h2>封面与海报</h2>
      <p>选配色、改文案，即可生成图片。也可以使用自己的背景图。</p>
      {(error || sheet.error) && <PlainError error={error || sheet.error} />}
      {sheet.error && (
        <button disabled={sheet.saving} onClick={() => void sheet.reload()}>
          重新读取（放弃本页未保存修改）
        </button>
      )}
      {(notice || sheet.notice) && (
        <p role="status">{notice || sheet.notice}</p>
      )}
      <div className="author-design-grid">
        <fieldset disabled={!sheet.loaded || sheet.saving || busy || imageBusy}>
          <legend>设计内容</legend>
          <button onClick={() => void loadCopy()}>使用已选书名与简介</button>
          <label>
            画面类型
            <select
              value={design.format}
              onChange={(e) =>
                sheet.change({
                  ...design,
                  format: e.target.value as Design["format"],
                })
              }
            >
              <option value="cover">封面 · 600 × 900</option>
              <option value="poster">海报 · 900 × 1200</option>
            </select>
          </label>
          <label>
            书名
            <input
              maxLength={40}
              value={design.title}
              onChange={(e) =>
                sheet.change({ ...design, title: e.target.value })
              }
            />
          </label>
          <label>
            作者
            <input
              maxLength={24}
              value={design.author}
              onChange={(e) =>
                sheet.change({ ...design, author: e.target.value })
              }
            />
          </label>
          <label>
            短简介
            <textarea
              maxLength={280}
              value={design.blurb}
              onChange={(e) =>
                sheet.change({ ...design, blurb: e.target.value })
              }
            />
          </label>
          <label>
            配色
            <select
              value={design.palette}
              onChange={(e) =>
                sheet.change({ ...design, palette: e.target.value })
              }
            >
              <option value="jade">青玉</option>
              <option value="night">夜蓝</option>
              <option value="plum">梅紫</option>
            </select>
          </label>
          <label>
            自己的背景图
            <input
              type="file"
              accept="image/png,image/jpeg"
              onChange={(e) => void upload(e.target.files?.[0])}
            />
          </label>
          {design.background && (
            <button onClick={() => sheet.change({ ...design, background: "" })}>
              改用内置背景
            </button>
          )}
          <div className="author-actions">
            <button disabled={!sheet.dirty} onClick={() => void sheet.save()}>
              保存设计，稍后继续
            </button>
            <button
              disabled={
                !design.title.trim() ||
                (!!design.background && design.background !== backgroundReady)
              }
              onClick={() => void saveImage()}
            >
              生成图片并保存
            </button>
          </div>
        </fieldset>
        <canvas
          ref={canvas}
          className="author-art"
          aria-label={`${design.title || "未命名"}的${design.format === "cover" ? "封面" : "海报"}预览`}
        />
      </div>
      <small>本地模板排版，不消耗 AI 额度。保存的文字仍可回来编辑。</small>
      <StudioImageGenerator
        state={state}
        onBusy={setImageBusy}
        disabled={busy || sheet.saving || !sheet.loaded}
        onUse={(id) => sheet.change({ ...design, background: id })}
      />
    </section>
  );
}
