import { saveExportFromLink } from "./localFiles";
import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { studioBase, uid, type StudioState } from "./studio";
import { useCompositionGuard } from "./ime";
import type { Atlas } from "./atlas";

type Source = {
  source_namespace: string;
  filename: string;
  content_base64: string;
  purpose: "own_work" | "research";
  assets: Record<string, string>;
};
type Card = { entity_id: string; name: string; secret: boolean };
type Preview = {
  preview_hash: string;
  format: string;
  document: { cards: Card[] };
  atlas: Atlas;
  chapters: { title: string; content: string }[];
  relations: unknown[];
  same_names: Record<string, string[]>;
  gaps: string[];
  existing_id_conflicts: string[];
  unknown_fields: unknown[];
  unknown_root_fields: string[];
  boundary: string;
};
type Batch = { id: string; preview: Preview; request: { source: Source } };
type AtlasPreview = {
  document: Atlas;
  preview_hash: string;
  revision: number;
  boundary: string;
};
function download(name: string, content: BlobPart) {
  const url = URL.createObjectURL(
    new Blob([content], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  void saveExportFromLink(a).catch(() => {});
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function encoded(file: File, limit: number) {
  if (file.size > limit) throw new Error("文件超过此入口上限，请分批导入。");
  let binary = "";
  for (const byte of new Uint8Array(await file.arrayBuffer()))
    binary += String.fromCharCode(byte);
  return btoa(binary);
}
export default function StudioWorldExchange({
  state,
  onBusy,
  onChanged,
}: {
  state: StudioState;
  onBusy: (v: boolean) => void;
  onChanged: () => Promise<void>;
}) {
  const path = studioBase(state.project) + "/workshop",
    ime = useCompositionGuard();
  const [source, setSource] = useState<Source>({
    source_namespace: "",
    filename: "",
    content_base64: "",
    purpose: "own_work",
    assets: {},
  });
  const [preview, setPreview] = useState<Preview>(),
    [batch, setBatch] = useState<Batch>();
  const [impact, setImpact] = useState<{
    selected_cards: string[];
    map_references: string[];
    imported_chapters: { title: string; accepted_version: string | null }[];
    boundary: string;
  }>();
  const [batches, setBatches] = useState<
    { id: string; filename: string; purpose: string }[]
  >([]);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [confirmed, setConfirmed] = useState(false);
  const [analysis, setAnalysis] = useState(false),
    [remote, setRemote] = useState(false),
    [atlasPreview, setAtlasPreview] = useState<AtlasPreview>();
  const [templateCards, setTemplateCards] = useState<Card[]>([]),
    [selected, setSelected] = useState<string[]>([]),
    [assetPath, setAssetPath] = useState("");
  const pending = useRef(uid()),
    atlasRequest = useRef(uid());
  const locked = busy || ime.composing,
    dirty = Boolean(source.content_base64 && !batch);
  useEffect(() => {
    let live = true;
    void api<typeof batches>(path + "/exchange/batches")
      .then((v) => {
        if (live) setBatches(v);
      })
      .catch((e) => {
        if (live) setError(String(e));
      });
    return () => {
      live = false;
    };
  }, [path]);
  useEffect(() => {
    onBusy(busy || dirty || ime.composing);
    return () => onBusy(false);
  }, [busy, dirty, ime.composing, onBusy]);
  async function act(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await work();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  function change(next: Source) {
    setSource(next);
    setPreview(undefined);
    setBatch(undefined);
    setImpact(undefined);
    setConfirmed(false);
    setAtlasPreview(undefined);
    pending.current = uid();
  }
  async function action(name: string) {
    if (!batch) return;
    await api(path + "/exchange/batches/" + batch.id + "/" + name, "POST", {
      confirmed,
      analysis_allowed: analysis,
      remote_processing_allowed: remote,
    });
    setNotice(
      name === "settings"
        ? "已生成待审设定版本。请到“世界与人物”打开历史版本，逐项确认资料后选用。"
        : name === "originals"
          ? "已导入章节原件，尚未接受为正式正文。"
          : name === "research"
            ? "已送入研究区，可从“来源研究”继续拆解。"
            : "已停止该批资料的后续采用；既有版本及原件保留。",
    );
    setConfirmed(false);
    await onChanged();
  }
  return (
    <section className="studio-card" {...ime.handlers}>
      <h2>世界资料导入与导出</h2>
      <p>
        支持世界工坊数据版本 2
        和墨境可编辑资料包。先检查原件、重名、缺口与冲突，再分别处理设定、正文或研究材料。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={busy}>
        <legend>选择资料</legend>
        <label>
          给来源起个名字（再次导入同一份资料时用原来的名字）
          <input
            value={source.source_namespace}
            maxLength={200}
            onChange={(e) =>
              change({ ...source, source_namespace: e.target.value })
            }
          />
        </label>
        <label>
          这份资料用来做什么
          <select
            value={source.purpose}
            onChange={(e) =>
              change({
                ...source,
                purpose: e.target.value as Source["purpose"],
              })
            }
          >
            <option value="own_work">我的作品，导入待审</option>
            <option value="research">他人作品，仅作研究</option>
          </select>
        </label>
        <label>
          选择设定文件（.json，最多 8 MB）
          <input
            type="file"
            accept=".json"
            disabled={locked}
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (file)
                void act(async () =>
                  change({
                    ...source,
                    filename: file.name,
                    content_base64: await encoded(file, 8000000),
                  }),
                );
            }}
          />
        </label>
        {source.filename && <p>已选择：{source.filename}</p>}
        <label>
          补充素材在存档中的相对路径
          <input
            value={assetPath}
            onChange={(e) => setAssetPath(e.target.value)}
            placeholder="素材/港口.png"
          />
        </label>
        <label>
          补充 PNG、JPEG 或 UTF-8 TXT（每份两 MB）
          <input
            type="file"
            accept=".png,.jpg,.jpeg,.txt"
            disabled={locked || !source.content_base64 || !assetPath}
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (file)
                void act(async () => {
                  change({
                    ...source,
                    assets: {
                      ...source.assets,
                      [assetPath]: await encoded(file, 2000000),
                    },
                  });
                  setAssetPath("");
                });
            }}
          />
        </label>
        {Object.keys(source.assets).map((name) => (
          <p key={name}>
            {name}{" "}
            <button
              disabled={locked}
              onClick={() => {
                const assets = { ...source.assets };
                delete assets[name];
                change({ ...source, assets });
              }}
            >
              移除附件
            </button>
          </p>
        ))}
        <button
          disabled={
            locked || !source.content_base64 || !source.source_namespace.trim()
          }
          onClick={() =>
            void act(async () => {
              setPreview(
                await api<Preview>(path + "/exchange/preview", "POST", source),
              );
              setConfirmed(false);
            })
          }
        >
          预览导入
        </button>
        <button
          disabled={locked}
          onClick={() =>
            change({ ...source, filename: "", content_base64: "", assets: {} })
          }
        >
          清除本次选择
        </button>
      </fieldset>
      {preview && (
        <section>
          <h3>导入预览</h3>
          <p>
            {preview.document.cards.length} 个词条，{preview.chapters.length}{" "}
            章正文，{preview.atlas.maps.length} 张地图，
            {preview.atlas.calendars.length} 套历法。
          </p>
          <p>{preview.boundary}</p>
          {preview.gaps.length > 0 && (
            <ul>
              {preview.gaps.map((g, i) => (
                <li key={i}>{g}</li>
              ))}
            </ul>
          )}
          {Object.entries(preview.same_names).map(([name, ids]) => (
            <p key={name}>
              重名：{name}（{ids.length} 个独立身份，不自动合并）
            </p>
          ))}
          {preview.existing_id_conflicts.length > 0 && (
            <p role="alert">
              {preview.existing_id_conflicts.length}{" "}
              个身份已存在。请在已有版本中逐项比较，不会覆盖作者修改。
            </p>
          )}
          {(preview.unknown_fields.length > 0 ||
            preview.unknown_root_fields.length > 0) && (
            <div>
              有部分内容暂时无法导入，原件副本仍会完整保留。
              <details>
                <summary>查看未转换字段</summary>
                <pre>
                  {JSON.stringify(
                    [preview.unknown_root_fields, preview.unknown_fields],
                    null,
                    2,
                  )}
                </pre>
              </details>
            </div>
          )}
          <details>
            <summary>检查词条和首章</summary>
            <ul>
              {preview.document.cards.map((c) => (
                <li key={c.entity_id}>
                  {c.name}
                  {c.secret ? "（作者秘密）" : ""}
                </li>
              ))}
            </ul>
            <pre>
              {preview.chapters[0]?.content.slice(0, 1500) ?? "此包不含正文。"}
            </pre>
          </details>
          <label>
            <input
              type="checkbox"
              checked={confirmed}
              disabled={locked}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            我已检查用途、缺口和所选操作；导入原件不等于接受正文
          </label>
          {!batch ? (
            <button
              disabled={locked || !confirmed}
              onClick={() =>
                void act(async () => {
                  const v = await api<Batch>(
                    path + "/exchange/import",
                    "POST",
                    {
                      request_id: pending.current,
                      source,
                      preview_hash: preview.preview_hash,
                      confirmed,
                    },
                  );
                  setBatch(v);
                  setConfirmed(false);
                  setBatches(await api(path + "/exchange/batches"));
                  setNotice("原件副本已保存，请选择接下来如何使用这份资料。");
                })
              }
            >
              保存导入批次
            </button>
          ) : (
            <>
              <p>已保存批次：{batch.id.slice(0, 8)}</p>
              {batch.request.source.purpose === "own_work" && (
                <>
                  <button
                    disabled={
                      locked || !confirmed || !preview.document.cards.length
                    }
                    onClick={() => void act(() => action("settings"))}
                  >
                    生成待审设定
                  </button>
                  <button
                    disabled={locked || !confirmed || !preview.chapters.length}
                    onClick={() => void act(() => action("originals"))}
                  >
                    导入章节原件
                  </button>
                  <button
                    disabled={locked}
                    onClick={() =>
                      void act(async () => {
                        setAtlasPreview(
                          await api(
                            path +
                              "/exchange/batches/" +
                              batch.id +
                              "/atlas-preview",
                          ),
                        );
                        atlasRequest.current = uid();
                      })
                    }
                  >
                    预览地图合并（先确认地点设定）
                  </button>
                </>
              )}
              <label>
                <input
                  type="checkbox"
                  checked={analysis}
                  disabled={locked}
                  onChange={(e) => {
                    setAnalysis(e.target.checked);
                    if (!e.target.checked) setRemote(false);
                  }}
                />
                允许分析这些正文
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={remote}
                  disabled={locked || !analysis}
                  onChange={(e) => setRemote(e.target.checked)}
                />
                允许发送至已配置模型服务
              </label>
              <button
                disabled={locked || !confirmed || !preview.chapters.length}
                onClick={() => void act(() => action("research"))}
              >
                送入研究区
              </button>
              <button
                disabled={locked}
                onClick={() =>
                  void act(async () => {
                    setImpact(
                      await api(
                        path + "/exchange/batches/" + batch.id + "/impact",
                      ),
                    );
                    setConfirmed(false);
                  })
                }
              >
                查看撤回影响
              </button>
              {impact && (
                <div>
                  <p>{impact.boundary}</p>
                  <p>
                    选用设定：{impact.selected_cards.join("、") || "无"}；地图：
                    {impact.map_references.join("、") || "无"}
                  </p>
                  <ul>
                    {impact.imported_chapters.map((c, i) => (
                      <li key={i}>
                        {c.title}：
                        {c.accepted_version
                          ? "已有接受正文，保留"
                          : "导入原件，保留"}
                      </li>
                    ))}
                  </ul>
                  <button
                    disabled={locked || !confirmed}
                    onClick={() => void act(() => action("withdraw"))}
                  >
                    确认停止后续采用
                  </button>
                </div>
              )}
              <button
                disabled={locked}
                onClick={() =>
                  download(
                    "导入原件.json",
                    Uint8Array.from(
                      atob(batch.request.source.content_base64),
                      (c) => c.charCodeAt(0),
                    ),
                  )
                }
              >
                导出保存的 JSON 原件
              </button>
            </>
          )}
        </section>
      )}
      {atlasPreview && (
        <section>
          <h3>地图合并预览</h3>
          <p>
            {atlasPreview.document.maps.length} 张地图；
            {atlasPreview.document.calendars.length} 套历法。
            {atlasPreview.boundary}
          </p>
          <button
            disabled={locked || !confirmed}
            onClick={() =>
              void act(async () => {
                await api(path + "/atlas/save", "POST", {
                  request_id: atlasRequest.current,
                  document: atlasPreview.document,
                  expected_revision: atlasPreview.revision,
                  preview_hash: atlasPreview.preview_hash,
                  note: "已核对世界资料导入地图与日期",
                  confirmed,
                });
                setAtlasPreview(undefined);
                setConfirmed(false);
                setNotice("地图与日期已保存，请到相应页面编辑。");
              })
            }
          >
            确认合并地图与日期
          </button>
        </section>
      )}
      <h3>历史批次</h3>
      <select
        value={batch?.id ?? ""}
        disabled={locked || dirty}
        onChange={(e) => {
          if (e.target.value)
            void act(async () => {
              const v = await api<Batch>(
                path + "/exchange/batches/" + e.target.value,
              );
              setBatch(v);
              setImpact(undefined);
              setPreview(v.preview);
              setSource(v.request.source);
              setConfirmed(false);
              setAtlasPreview(undefined);
            });
        }}
      >
        <option value="">选择已保存批次</option>
        {batches.map((b) => (
          <option key={b.id} value={b.id}>
            {b.filename} · {b.id.slice(0, 8)}
          </option>
        ))}
      </select>
      <h3>可编辑导出与独立模板</h3>
      <p>
        可编辑包包含当前选用的作者设定（含秘密）及地图历法，不含正文和历史。完整迁移请使用工作区备份。模板只复制勾选的非秘密词条，不复制人物披露记录和底图。
      </p>
      <button
        disabled={locked}
        onClick={() =>
          void act(async () =>
            download(
              "墨境世界资料.json",
              JSON.stringify(
                await api(path + "/exchange/export", "POST", {
                  mode: "editable",
                  entity_ids: [],
                }),
                null,
                2,
              ),
            ),
          )
        }
      >
        导出作者可编辑资料
      </button>
      <button
        disabled={locked}
        onClick={() =>
          void act(async () => {
            const world = await api<{
              selected: { document: { cards: Card[] } } | null;
            }>(path + "/world/state");
            setTemplateCards(
              world.selected?.document.cards.filter((c) => !c.secret) ?? [],
            );
            setSelected([]);
          })
        }
      >
        选择模板词条
      </button>
      {templateCards.map((c) => (
        <label key={c.entity_id}>
          <input
            type="checkbox"
            disabled={locked}
            checked={selected.includes(c.entity_id)}
            onChange={(e) =>
              setSelected(
                e.target.checked
                  ? [...selected, c.entity_id]
                  : selected.filter((id) => id !== c.entity_id),
              )
            }
          />
          {c.name}
        </label>
      ))}
      <button
        disabled={locked || !selected.length}
        onClick={() =>
          void act(async () =>
            download(
              "墨境世界模板.json",
              JSON.stringify(
                await api(path + "/exchange/export", "POST", {
                  mode: "template",
                  entity_ids: selected,
                }),
                null,
                2,
              ),
            ),
          )
        }
      >
        导出选中模板
      </button>
    </section>
  );
}
