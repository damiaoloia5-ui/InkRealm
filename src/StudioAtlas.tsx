import { saveExportFromLink } from "./localFiles";
import PlainError from "./PlainError";
import { useEffect, useRef, useState } from "react";
import { api, exportText } from "./api";
import { studioBase, uid, type StudioState } from "./studio";
import { useCompositionGuard } from "./ime";
import {
  blankAtlas,
  type Atlas,
  type MapSheet,
  type Calendar,
  type DateEvent,
} from "./atlas";
type AtlasState = { revision: number; current: { document: Atlas } | null };
type Preview = {
  preview_hash: string;
  revision: number;
  boundary: string;
  calendar_affected_events: string[];
  layout_and_route_changes: {
    layout_only_moved: string[];
    removed_view_pins: string[];
    route_semantics_changed: boolean;
    hierarchy_changed: string[];
  }[];
  resolved_dates: Record<string, { calendar_id: string; day: number } | null>;
};
export default function StudioAtlas({
  state,
  onBusy,
}: {
  state: StudioState;
  onBusy: (v: boolean) => void;
}) {
  const base = studioBase(state.project),
    path = base + "/workshop/atlas",
    ime = useCompositionGuard();
  const [saved, setSaved] = useState<AtlasState>(),
    [doc, setDoc] = useState<Atlas>(blankAtlas),
    [mapIndex, setMapIndex] = useState(0),
    [calendarIndex, setCalendarIndex] = useState(0);
  const [busy, setBusy] = useState(false),
    [dirty, setDirty] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [preview, setPreview] = useState<Preview>(),
    [note, setNote] = useState(""),
    [confirmed, setConfirmed] = useState(false);
  const [entities, setEntities] = useState<
      { id: string; name: string; entity_type: string }[]
    >([]),
    [search, setSearch] = useState(""),
    [viewPolicy, setViewPolicy] = useState("author"),
    [viewCharacter, setViewCharacter] = useState("");
  const [viewAxis, setViewAxis] = useState("主时间线"),
    [viewAt, setViewAt] = useState(0),
    [viewChapter, setViewChapter] = useState(1),
    [exported, setExported] = useState<{ document: Atlas; format: string }>();
  const svg = useRef<SVGSVGElement | null>(null),
    drag = useRef<string | null>(null),
    pending = useRef<{ key: string; id: string } | undefined>(undefined);
  const locked = busy || ime.composing,
    sheet = doc.maps[mapIndex],
    cal = doc.calendars[calendarIndex];
  useEffect(() => {
    let live = true;
    void api<AtlasState>(path + "/state")
      .then((s) => {
        if (live) {
          setSaved(s);
          setDoc(s.current?.document ?? blankAtlas);
        }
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
    try {
      await work();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  function change(value: Atlas) {
    setDoc(value);
    setDirty(true);
    setPreview(undefined);
    setExported(undefined);
    pending.current = undefined;
  }
  function editMap(patch: Partial<MapSheet>) {
    change({
      ...doc,
      maps: doc.maps.map((m, i) => (i === mapIndex ? { ...m, ...patch } : m)),
    });
  }
  function editCal(patch: Partial<Calendar>) {
    change({
      ...doc,
      calendars: doc.calendars.map((c, i) =>
        i === calendarIndex ? { ...c, ...patch } : c,
      ),
    });
  }
  function editEvent(i: number, patch: Partial<DateEvent>) {
    change({
      ...doc,
      events: doc.events.map((e, n) => (n === i ? { ...e, ...patch } : e)),
    });
  }
  const name = (id: string) =>
    entities.find((e) => e.id === id)?.name ?? id.slice(0, 8);
  async function imageFile(file: File) {
    if (file.size > 2000000) throw new Error("底图最多两 MB");
    const bytes = new Uint8Array(await file.arrayBuffer());
    let raw = "";
    for (const byte of bytes) raw += String.fromCharCode(byte);
    const v = await api<{ base64: string; sha256: string }>(
      path + "/image",
      "POST",
      { content_base64: btoa(raw) },
    );
    editMap({
      image_base64: v.base64,
      image_sha256: v.sha256,
      background_public: false,
    });
  }
  function downloadJSON() {
    if (!exported) return;
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(exported, null, 2)], {
        type: "application/json",
      }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = "地图与日期.json";
    void saveExportFromLink(a)
      .then(() =>
        setNotice(
          "地图与日期已加密保存，可在资料柜查看。这份文件不包含完整作品备份。",
        ),
      )
      .catch((e) => setError(String(e)));
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  async function exportPng() {
    if (!svg.current) return;
    const text = new XMLSerializer().serializeToString(svg.current);
    const url = URL.createObjectURL(
      new Blob([text], { type: "image/svg+xml" }),
    );
    try {
      const image = new Image();
      await new Promise<void>((resolve, reject) => {
        image.onload = () => resolve();
        image.onerror = () => reject(new Error("地图图像转换失败"));
        image.src = url;
      });
      const canvas = document.createElement("canvas");
      canvas.width = 1200;
      canvas.height = 1200;
      const ctx = canvas.getContext("2d");
      if (!ctx) throw new Error("画布不可用");
      ctx.drawImage(image, 0, 0, 1200, 1200);
      const data = await new Promise<Blob>((resolve, reject) =>
        canvas.toBlob(
          (b) => (b ? resolve(b) : reject(new Error("导出失败"))),
          "image/png",
        ),
      );
      const download = URL.createObjectURL(data);
      const a = document.createElement("a");
      a.href = download;
      a.download = "作者地图.png";
      await saveExportFromLink(a);
      setNotice("作者地图已加密保存，可在资料柜查看图片。");
      setTimeout(() => URL.revokeObjectURL(download), 1000);
    } finally {
      URL.revokeObjectURL(url);
    }
  }
  return (
    <section className="studio-panel" {...ime.handlers}>
      <h2>地图、路线与日期</h2>
      <p>
        图钉移动只改变布局。地理距离、旅行时间和故事日期分别记录，不以像素或章序推算。
      </p>
      {error && <PlainError error={error} />}
      {notice && <p role="status">{notice}</p>}
      <label>
        检索地点／势力／人物
        <input
          value={search}
          readOnly={busy}
          onChange={(e) => setSearch(e.target.value)}
        />
      </label>
      <button
        disabled={locked}
        onClick={() =>
          void act(async () => {
            const r = await api<{ items: typeof entities }>(
              `${base}/memory-explorer-options?search=${encodeURIComponent(search)}`,
            );
            setEntities(r.items);
          })
        }
      >
        查找人物或事物
      </button>
      <h3>地图</h3>
      {doc.maps.map((m, i) => (
        <button
          key={m.id}
          disabled={locked}
          aria-pressed={i === mapIndex}
          onClick={() => setMapIndex(i)}
        >
          {m.name}
        </button>
      ))}
      <button
        disabled={locked || doc.maps.length >= 16}
        onClick={() => {
          change({
            ...doc,
            maps: [
              ...doc.maps,
              {
                id: uid(),
                name: "新地图",
                parent_map_id: null,
                story: {
                  axis: null,
                  start: null,
                  end: null,
                  label: "时间未知",
                },
                narrative: { chapter: 1, scene: 1 },
                pins: [],
                routes: [],
                regions: [],
                image_base64: null,
                image_sha256: null,
                background_public: false,
              },
            ],
          });
          setMapIndex(doc.maps.length);
        }}
      >
        新建地图
      </button>
      {sheet && (
        <>
          <button
            disabled={
              locked || doc.maps.some((m) => m.parent_map_id === sheet.id)
            }
            onClick={() => {
              change({
                ...doc,
                maps: doc.maps.filter((m) => m.id !== sheet.id),
              });
              setMapIndex(0);
            }}
          >
            移除此地图视图（保留人物或事物；有子地图时先调整层级）
          </button>
          <label>
            地图名称
            <input
              value={sheet.name}
              readOnly={busy}
              onChange={(e) => editMap({ name: e.target.value })}
            />
          </label>
          <label>
            上级地图
            <select
              value={sheet.parent_map_id ?? ""}
              disabled={locked}
              onChange={(e) =>
                editMap({ parent_map_id: e.target.value || null })
              }
            >
              <option value="">无</option>
              {doc.maps
                .filter((m) => m.id !== sheet.id)
                .map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.name}
                  </option>
                ))}
            </select>
          </label>
          <label>
            底图 PNG/JPEG
            <input
              type="file"
              accept="image/png,image/jpeg"
              disabled={locked}
              onChange={(e) => {
                const f = e.target.files?.[0];
                e.target.value = "";
                if (f) void act(() => imageFile(f));
              }}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={sheet.background_public}
              disabled={locked}
              onChange={(e) => editMap({ background_public: e.target.checked })}
            />
            确认底图全部标签均可公开（否则人物／读者导出不带底图）
          </label>
          <label>
            故事时间轴
            <input
              value={sheet.story.axis ?? ""}
              readOnly={busy}
              onChange={(e) =>
                editMap({
                  story: {
                    ...sheet.story,
                    axis: e.target.value || null,
                    start: e.target.value ? (sheet.story.start ?? 0) : null,
                    end: null,
                  },
                })
              }
            />
          </label>
          <label>
            生效时间
            <input
              type="number"
              min={0}
              value={sheet.story.start ?? ""}
              disabled={locked || !sheet.story.axis}
              onChange={(e) =>
                editMap({
                  story: { ...sheet.story, start: Number(e.target.value) },
                })
              }
            />
          </label>
          <label>
            失效时间（空为开放）
            <input
              type="number"
              min={0}
              value={sheet.story.end ?? ""}
              disabled={locked || !sheet.story.axis}
              onChange={(e) =>
                editMap({
                  story: {
                    ...sheet.story,
                    end: e.target.value ? Number(e.target.value) : null,
                  },
                })
              }
            />
          </label>
          <label>
            时间原始表达
            <input
              value={sheet.story.label}
              readOnly={busy}
              onChange={(e) =>
                editMap({ story: { ...sheet.story, label: e.target.value } })
              }
            />
          </label>
          <svg
            preserveAspectRatio="none"
            ref={svg}
            xmlns="http://www.w3.org/2000/svg"
            viewBox="0 0 1000 1000"
            role="img"
            aria-label="作者地图布局"
            style={{
              width: "100%",
              maxHeight: 520,
              touchAction: "none",
              background: "#f4eedf",
            }}
            onPointerMove={(e) => {
              if (!drag.current || locked || !svg.current) return;
              const r = svg.current.getBoundingClientRect();
              const x = Math.min(
                  1000,
                  Math.max(0, ((e.clientX - r.left) / r.width) * 1000),
                ),
                y = Math.min(
                  1000,
                  Math.max(0, ((e.clientY - r.top) / r.height) * 1000),
                );
              editMap({
                pins: sheet.pins.map((p) =>
                  p.entity_id === drag.current ? { ...p, x, y } : p,
                ),
              });
            }}
            onPointerUp={() => {
              drag.current = null;
            }}
            onPointerCancel={() => {
              drag.current = null;
            }}
          >
            <rect width="1000" height="1000" fill="#f4eedf" />
            {sheet.image_base64 && (
              <image
                href={"data:image/png;base64," + sheet.image_base64}
                width="1000"
                height="1000"
                preserveAspectRatio="none"
              />
            )}
            {sheet.regions.map((r, i) => (
              <g key={i}>
                <polygon
                  points={r.points.map((p) => p.join(",")).join(" ")}
                  fill="#c5975540"
                  stroke="#8c662f"
                />
                <text x={r.points[0][0]} y={r.points[0][1]}>
                  {r.label}
                </text>
              </g>
            ))}
            {sheet.routes.map((r) => {
              const a = sheet.pins.find((p) => p.entity_id === r.from_id),
                b = sheet.pins.find((p) => p.entity_id === r.to_id);
              return a && b ? (
                <g key={r.id}>
                  <line
                    x1={a.x}
                    y1={a.y}
                    x2={b.x}
                    y2={b.y}
                    stroke="#80725b"
                    strokeWidth={3}
                    strokeDasharray={
                      r.availability === "closed" ? "6 6" : undefined
                    }
                  />
                  <text x={(a.x + b.x) / 2} y={(a.y + b.y) / 2}>
                    {r.one_way ? "→ " : ""}
                    {r.label}
                  </text>
                </g>
              ) : null;
            })}
            {sheet.pins.map((p) => (
              <g
                key={p.entity_id}
                onPointerDown={(e) => {
                  if (locked) return;
                  drag.current = p.entity_id;
                  e.currentTarget.setPointerCapture(e.pointerId);
                }}
              >
                <circle cx={p.x} cy={p.y} r={10} fill="#594b3f" />
                <text x={p.x + 15} y={p.y}>
                  {name(p.entity_id)}
                </text>
              </g>
            ))}
          </svg>
          <button disabled={locked} onClick={() => void act(exportPng)}>
            导出当前作者地图 PNG
          </button>
          {notice && <p role="status">{notice}</p>}
          <h4>图钉与地点层级</h4>
          {entities
            .filter(
              (e) =>
                e.entity_type === "place" &&
                !sheet.pins.some((p) => p.entity_id === e.id),
            )
            .map((e) => (
              <button
                key={e.id}
                disabled={locked}
                onClick={() =>
                  editMap({
                    pins: [
                      ...sheet.pins,
                      {
                        entity_id: e.id,
                        parent_entity_id: null,
                        x: 500,
                        y: 500,
                      },
                    ],
                  })
                }
              >
                放置 {e.name}
              </button>
            ))}
          {sheet.pins.map((p) => (
            <fieldset key={p.entity_id}>
              <legend>{name(p.entity_id)}</legend>
              {(["x", "y"] as const).map((k) => (
                <label key={k}>
                  布局 {k}
                  <input
                    type="number"
                    min={0}
                    max={1000}
                    value={Math.round(p[k])}
                    disabled={locked}
                    onChange={(e) =>
                      editMap({
                        pins: sheet.pins.map((n) =>
                          n.entity_id === p.entity_id
                            ? { ...n, [k]: Number(e.target.value) }
                            : n,
                        ),
                      })
                    }
                  />
                </label>
              ))}
              <label>
                上级地点
                <select
                  value={p.parent_entity_id ?? ""}
                  disabled={locked}
                  onChange={(e) =>
                    editMap({
                      pins: sheet.pins.map((n) =>
                        n.entity_id === p.entity_id
                          ? { ...n, parent_entity_id: e.target.value || null }
                          : n,
                      ),
                    })
                  }
                >
                  <option value="">无</option>
                  {entities
                    .filter(
                      (e) => e.entity_type === "place" && e.id !== p.entity_id,
                    )
                    .map((e) => (
                      <option key={e.id} value={e.id}>
                        {e.name}
                      </option>
                    ))}
                </select>
              </label>
              <button
                disabled={
                  locked ||
                  sheet.routes.some(
                    (r) => r.from_id === p.entity_id || r.to_id === p.entity_id,
                  )
                }
                onClick={() =>
                  editMap({
                    pins: sheet.pins.filter((n) => n.entity_id !== p.entity_id),
                  })
                }
              >
                移除图钉（保留地点）
              </button>
            </fieldset>
          ))}
          <h4>路线</h4>
          <button
            disabled={locked || sheet.pins.length < 2}
            onClick={() =>
              editMap({
                routes: [
                  ...sheet.routes,
                  {
                    id: uid(),
                    from_id: sheet.pins[0].entity_id,
                    to_id: sheet.pins[1].entity_id,
                    label: "新路线",
                    one_way: false,
                    availability: "unknown",
                    conditions: "待确认",
                    distance_km: null,
                    travel_hours: null,
                    speed_kmh: null,
                    visibility: { reader: false, characters: [] },
                  },
                ],
              })
            }
          >
            增加路线
          </button>
          {sheet.routes.map((r, i) => (
            <fieldset key={r.id}>
              <legend>{r.label}</legend>
              {(["from_id", "to_id"] as const).map((key, j) => (
                <label key={key}>
                  {j ? "终点" : "起点"}
                  <select
                    value={r[key]}
                    disabled={locked}
                    onChange={(e) =>
                      editMap({
                        routes: sheet.routes.map((n, k) =>
                          k === i ? { ...n, [key]: e.target.value } : n,
                        ),
                      })
                    }
                  >
                    {sheet.pins.map((p) => (
                      <option key={p.entity_id} value={p.entity_id}>
                        {name(p.entity_id)}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
              <label>
                名称
                <input
                  value={r.label}
                  readOnly={busy}
                  onChange={(e) =>
                    editMap({
                      routes: sheet.routes.map((n, k) =>
                        k === i ? { ...n, label: e.target.value } : n,
                      ),
                    })
                  }
                />
              </label>
              <label>
                通行
                <select
                  value={r.availability}
                  disabled={locked}
                  onChange={(e) =>
                    editMap({
                      routes: sheet.routes.map((n, k) =>
                        k === i ? { ...n, availability: e.target.value } : n,
                      ),
                    })
                  }
                >
                  {Object.entries({
                    unknown: "未知",
                    open: "开放",
                    closed: "封闭",
                    seasonal: "季节可用",
                    permit: "需要许可",
                    ability: "特定能力",
                  }).map(([k, l]) => (
                    <option key={k} value={k}>
                      {l}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                条件
                <input
                  value={r.conditions}
                  readOnly={busy}
                  onChange={(e) =>
                    editMap({
                      routes: sheet.routes.map((n, k) =>
                        k === i ? { ...n, conditions: e.target.value } : n,
                      ),
                    })
                  }
                />
              </label>
              {(["distance_km", "travel_hours", "speed_kmh"] as const).map(
                (key, j) => (
                  <label key={key}>
                    {
                      [
                        "距离（公里）",
                        "已设旅行小时",
                        "已设速度（公里／小时）",
                      ][j]
                    }
                    <input
                      type="number"
                      min={0}
                      value={r[key] ?? ""}
                      disabled={locked}
                      onChange={(e) =>
                        editMap({
                          routes: sheet.routes.map((n, k) =>
                            k === i
                              ? {
                                  ...n,
                                  [key]: e.target.value
                                    ? Number(e.target.value)
                                    : null,
                                }
                              : n,
                          ),
                        })
                      }
                    />
                  </label>
                ),
              )}
              {r.distance_km && r.speed_kmh && (
                <p>
                  按作者给定条件估计：{(r.distance_km / r.speed_kmh).toFixed(2)}{" "}
                  小时；不包括停留或通行阻碍。
                </p>
              )}
              <label>
                <input
                  type="checkbox"
                  checked={r.one_way}
                  disabled={locked}
                  onChange={(e) =>
                    editMap({
                      routes: sheet.routes.map((n, k) =>
                        k === i ? { ...n, one_way: e.target.checked } : n,
                      ),
                    })
                  }
                />
                单向
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={r.visibility.reader}
                  disabled={locked}
                  onChange={(e) =>
                    editMap({
                      routes: sheet.routes.map((n, k) =>
                        k === i
                          ? {
                              ...n,
                              visibility: {
                                ...n.visibility,
                                reader: e.target.checked,
                              },
                            }
                          : n,
                      ),
                    })
                  }
                />
                读者可知路线
              </label>
              {entities
                .filter((e) => e.entity_type === "character")
                .map((e) => (
                  <label key={e.id}>
                    <input
                      type="checkbox"
                      checked={r.visibility.characters.includes(e.id)}
                      disabled={locked}
                      onChange={() =>
                        editMap({
                          routes: sheet.routes.map((n, k) =>
                            k === i
                              ? {
                                  ...n,
                                  visibility: {
                                    ...n.visibility,
                                    characters:
                                      n.visibility.characters.includes(e.id)
                                        ? n.visibility.characters.filter(
                                            (id) => id !== e.id,
                                          )
                                        : [...n.visibility.characters, e.id],
                                  },
                                }
                              : n,
                          ),
                        })
                      }
                    />
                    {e.name} 知道路线
                  </label>
                ))}
              <button
                disabled={locked}
                onClick={() =>
                  editMap({ routes: sheet.routes.filter((_, k) => k !== i) })
                }
              >
                移除路线
              </button>
            </fieldset>
          ))}
          <h4>势力区域</h4>
          {entities
            .filter((e) => e.entity_type === "organization")
            .map((e) => (
              <button
                key={e.id}
                disabled={locked}
                onClick={() =>
                  editMap({
                    regions: [
                      ...sheet.regions,
                      {
                        faction_id: e.id,
                        label: e.name,
                        points: [
                          [100, 100],
                          [400, 100],
                          [400, 400],
                          [100, 400],
                        ],
                        visibility: { reader: false, characters: [] },
                      },
                    ],
                  })
                }
              >
                标注 {e.name}
              </button>
            ))}
          {sheet.regions.map((region, i) => (
            <fieldset key={i}>
              <label>
                <input
                  type="checkbox"
                  disabled={locked}
                  checked={region.visibility.reader}
                  onChange={(e) =>
                    editMap({
                      regions: sheet.regions.map((r, n) =>
                        n === i
                          ? {
                              ...r,
                              visibility: {
                                ...r.visibility,
                                reader: e.target.checked,
                              },
                            }
                          : r,
                      ),
                    })
                  }
                />
                读者可知此势力区域
              </label>
              {entities
                .filter((e) => e.entity_type === "character")
                .map((e) => (
                  <label key={e.id}>
                    <input
                      type="checkbox"
                      disabled={locked}
                      checked={region.visibility.characters.includes(e.id)}
                      onChange={(v) =>
                        editMap({
                          regions: sheet.regions.map((r, n) =>
                            n === i
                              ? {
                                  ...r,
                                  visibility: {
                                    ...r.visibility,
                                    characters: v.target.checked
                                      ? [...r.visibility.characters, e.id]
                                      : r.visibility.characters.filter(
                                          (id) => id !== e.id,
                                        ),
                                  },
                                }
                              : r,
                          ),
                        })
                      }
                    />
                    {e.name} 可知此区域
                  </label>
                ))}
              <legend>{region.label}</legend>
              {region.points.map((p, n) => (
                <label key={n}>
                  顶点 {n + 1}
                  {([0, 1] as const).map((axis) => (
                    <input
                      key={axis}
                      aria-label={`区域顶点 ${n + 1} ${axis ? "纵" : "横"}坐标`}
                      type="number"
                      min={0}
                      max={1000}
                      value={p[axis]}
                      disabled={locked}
                      onChange={(e) =>
                        editMap({
                          regions: sheet.regions.map((r, k) =>
                            k === i
                              ? {
                                  ...r,
                                  points: r.points.map((point, j) =>
                                    j === n
                                      ? point.map((v, a) =>
                                          a === axis
                                            ? Number(e.target.value)
                                            : v,
                                        )
                                      : point,
                                  ),
                                }
                              : r,
                          ),
                        })
                      }
                    />
                  ))}
                </label>
              ))}
              <button
                disabled={locked}
                onClick={() =>
                  editMap({ regions: sheet.regions.filter((_, n) => n !== i) })
                }
              >
                移除此区域标注
              </button>
            </fieldset>
          ))}
        </>
      )}
      <h3>历法</h3>
      {doc.calendars.map((c, i) => (
        <button
          key={c.id}
          disabled={locked}
          onClick={() => setCalendarIndex(i)}
        >
          {c.name}
        </button>
      ))}
      <button
        disabled={locked || doc.calendars.length >= 16}
        onClick={() => {
          change({
            ...doc,
            calendars: [
              ...doc.calendars,
              {
                id: uid(),
                name: "新历法",
                era: "纪元",
                year_name: "年",
                months: [{ name: "初月", days: 30 }],
                weekdays: [],
                mapping_note: "固定月长；没有跨历法换算。",
              },
            ],
          });
          setCalendarIndex(doc.calendars.length);
        }}
      >
        新历法
      </button>
      {cal && (
        <>
          <button
            disabled={
              locked || doc.events.some((e) => e.calendar_id === cal.id)
            }
            onClick={() => {
              change({
                ...doc,
                calendars: doc.calendars.filter((c) => c.id !== cal.id),
              });
              setCalendarIndex(0);
            }}
          >
            移除此历法（先解除日期事件引用）
          </button>
          {(["name", "era", "year_name", "mapping_note"] as const).map(
            (k, i) => (
              <label key={k}>
                {["名称", "纪元", "年单位", "换算与未知说明"][i]}
                <input
                  value={cal[k]}
                  readOnly={busy}
                  onChange={(e) => editCal({ [k]: e.target.value })}
                />
              </label>
            ),
          )}
          {cal.months.map((m, i) => (
            <div key={i}>
              <label>
                月份名称
                <input
                  value={m.name}
                  readOnly={busy}
                  onChange={(e) =>
                    editCal({
                      months: cal.months.map((v, n) =>
                        n === i ? { ...v, name: e.target.value } : v,
                      ),
                    })
                  }
                />
              </label>
              <label>
                天数
                <input
                  type="number"
                  min={1}
                  max={1000}
                  value={m.days}
                  disabled={locked}
                  onChange={(e) =>
                    editCal({
                      months: cal.months.map((v, n) =>
                        n === i ? { ...v, days: Number(e.target.value) } : v,
                      ),
                    })
                  }
                />
              </label>
            </div>
          ))}
          <button
            disabled={locked || cal.months.length >= 48}
            onClick={() =>
              editCal({ months: [...cal.months, { name: "新月", days: 30 }] })
            }
          >
            增加月份
          </button>
          <label>
            星期名称（每行一项）
            <textarea
              value={cal.weekdays.join("\n")}
              readOnly={busy}
              onChange={(e) =>
                editCal({ weekdays: e.target.value.split("\n") })
              }
            />
          </label>
        </>
      )}
      <h4>日期与事件</h4>
      <button
        disabled={locked || doc.events.length >= 2000}
        onClick={() =>
          change({
            ...doc,
            events: [
              ...doc.events,
              {
                id: uid(),
                entity_id: null,
                title: "新事件",
                calendar_id: null,
                year: null,
                month: null,
                day: null,
                original: "时间未定",
                relative_to: null,
                relative_days: null,
                uncertainty: "尚未核对",
                narrative: { chapter: 1, scene: 1 },
                visibility: { reader: false, characters: [] },
              },
            ],
          })
        }
      >
        增加日期事件
      </button>
      {doc.events.map((e, i) => (
        <fieldset key={e.id}>
          <legend>{e.title}</legend>
          <button
            disabled={locked || doc.events.some((v) => v.relative_to === e.id)}
            onClick={() =>
              change({
                ...doc,
                events: doc.events.filter((v) => v.id !== e.id),
              })
            }
          >
            移除日期条目（保留正文事件；先解除相对引用）
          </button>
          <label>
            名称
            <input
              value={e.title}
              readOnly={busy}
              onChange={(v) => editEvent(i, { title: v.target.value })}
            />
          </label>
          <label>
            原始日期表述
            <input
              value={e.original}
              readOnly={busy}
              onChange={(v) => editEvent(i, { original: v.target.value })}
            />
          </label>
          <label>
            不确定区间与说明
            <input
              value={e.uncertainty}
              readOnly={busy}
              onChange={(v) => editEvent(i, { uncertainty: v.target.value })}
            />
          </label>
          <label>
            历法
            <select
              value={e.calendar_id ?? ""}
              disabled={locked}
              onChange={(v) =>
                editEvent(i, {
                  calendar_id: v.target.value || null,
                  year: null,
                  month: null,
                  day: null,
                })
              }
            >
              <option value="">未知或相对日期</option>
              {doc.calendars.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
          {(["year", "month", "day"] as const).map((k, j) => (
            <label key={k}>
              {["年", "月序", "日"][j]}
              <input
                type="number"
                min={k === "year" ? 0 : 1}
                value={e[k] ?? ""}
                disabled={locked || !e.calendar_id}
                onChange={(v) =>
                  editEvent(i, {
                    [k]: v.target.value ? Number(v.target.value) : null,
                  })
                }
              />
            </label>
          ))}
          <label>
            相对事件
            <select
              value={e.relative_to ?? ""}
              disabled={locked}
              onChange={(v) =>
                editEvent(i, {
                  relative_to: v.target.value || null,
                  relative_days: v.target.value ? 0 : null,
                  year: null,
                  month: null,
                  day: null,
                })
              }
            >
              <option value="">无</option>
              {doc.events
                .filter((n) => n.id !== e.id)
                .map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.title}
                  </option>
                ))}
            </select>
          </label>
          {e.relative_to && (
            <label>
              相隔天数
              <input
                type="number"
                value={e.relative_days ?? 0}
                disabled={locked}
                onChange={(v) =>
                  editEvent(i, { relative_days: Number(v.target.value) })
                }
              />
            </label>
          )}
          <label>
            在第几章出现
            <input
              type="number"
              min={1}
              value={e.narrative.chapter}
              disabled={locked}
              onChange={(v) =>
                editEvent(i, {
                  narrative: {
                    ...e.narrative,
                    chapter: Number(v.target.value),
                  },
                })
              }
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={e.visibility.reader}
              disabled={locked}
              onChange={(v) =>
                editEvent(i, {
                  visibility: { ...e.visibility, reader: v.target.checked },
                })
              }
            />
            读者可见日期事件
          </label>
          {entities
            .filter((c) => c.entity_type === "character")
            .map((c) => (
              <label key={c.id}>
                <input
                  type="checkbox"
                  disabled={locked}
                  checked={e.visibility.characters.includes(c.id)}
                  onChange={(v) =>
                    editEvent(i, {
                      visibility: {
                        ...e.visibility,
                        characters: v.target.checked
                          ? [...e.visibility.characters, c.id]
                          : e.visibility.characters.filter((id) => id !== c.id),
                      },
                    })
                  }
                />
                {c.name} 可知此日期事件
              </label>
            ))}
        </fieldset>
      ))}
      <button
        disabled={locked}
        onClick={() =>
          void act(async () => {
            const clean = {
              ...doc,
              calendars: doc.calendars.map((c) => ({
                ...c,
                weekdays: c.weekdays.filter((s) => s.trim()),
              })),
            };
            setDoc(clean);
            setPreview(await api<Preview>(path + "/preview", "POST", clean));
            setConfirmed(false);
          })
        }
      >
        预览地图与日期影响
      </button>
      {preview && (
        <div>
          <p>{preview.boundary}</p>
          <p>
            日期受影响事件 {preview.calendar_affected_events.length}{" "}
            项。移动图钉{" "}
            {preview.layout_and_route_changes.reduce(
              (n, v) => n + v.layout_only_moved.length,
              0,
            )}{" "}
            个。
          </p>
          {Object.entries(preview.resolved_dates).map(([id, value]) => (
            <p key={id}>
              {doc.events.find((e) => e.id === id)?.title}：
              {value ? `同历法第 ${value.day} 日` : "无法可靠换算，保留原表达"}
            </p>
          ))}
          <label>
            保存说明
            <input
              value={note}
              readOnly={busy}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={confirmed}
              disabled={locked}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            确认布局、路线语义和日期影响
          </label>
          <button
            disabled={locked || !confirmed || !note.trim()}
            onClick={() =>
              void act(async () => {
                const packet = {
                  expected_revision: preview.revision,
                  preview_hash: preview.preview_hash,
                  document: doc,
                  note,
                  confirmed: true,
                };
                const key = JSON.stringify(packet);
                if (pending.current?.key !== key)
                  pending.current = { key, id: uid() };
                await api(path + "/save", "POST", {
                  ...packet,
                  request_id: pending.current.id,
                });
                const current = await api<AtlasState>(path + "/state");
                setSaved(current);
                setDoc(current.current?.document ?? blankAtlas);
                setDirty(false);
                setPreview(undefined);
              })
            }
          >
            保存版本
          </button>
        </div>
      )}
      <details>
        <summary>按视角导出</summary>
        <label>
          视角
          <select
            value={viewPolicy}
            disabled={locked}
            onChange={(e) => {
              setViewPolicy(e.target.value);
              setExported(undefined);
            }}
          >
            <option value="author">作者完整数据</option>
            <option value="character">指定人物</option>
            <option value="reader">读者</option>
          </select>
        </label>
        {viewPolicy === "character" && (
          <label>
            人物
            <select
              value={viewCharacter}
              disabled={locked}
              onChange={(e) => {
                setViewCharacter(e.target.value);
                setExported(undefined);
              }}
            >
              <option value="">选择人物</option>
              {entities
                .filter((e) => e.entity_type === "character")
                .map((e) => (
                  <option key={e.id} value={e.id}>
                    {e.name}
                  </option>
                ))}
            </select>
          </label>
        )}
        <label>
          时间轴
          <input
            value={viewAxis}
            readOnly={busy}
            onChange={(e) => {
              setViewAxis(e.target.value);
              setExported(undefined);
            }}
          />
        </label>
        <label>
          时间点
          <input
            type="number"
            min={0}
            value={viewAt}
            disabled={locked}
            onChange={(e) => {
              setViewAt(Number(e.target.value));
              setExported(undefined);
            }}
          />
        </label>
        <label>
          章位
          <input
            type="number"
            min={1}
            value={viewChapter}
            disabled={locked}
            onChange={(e) => {
              setViewChapter(Number(e.target.value));
              setExported(undefined);
            }}
          />
        </label>
        <button
          disabled={
            locked || dirty || (viewPolicy === "character" && !viewCharacter)
          }
          onClick={() =>
            void act(async () =>
              setExported(
                await api(path + "/export", "POST", {
                  policy: viewPolicy,
                  character_id:
                    viewPolicy === "character" ? viewCharacter : null,
                  story_axis: viewAxis || null,
                  story_at: viewAxis ? viewAt : null,
                  narrative: { chapter: viewChapter, scene: 1 },
                }),
              ),
            )
          }
        >
          服务端过滤导出预览
        </button>
        {exported && (
          <>
            <p>
              可导出地图 {exported.document.maps.length} 张；事件{" "}
              {exported.document.events.length}{" "}
              项。受限视角不包含未披露地点、秘密底图或隐藏路线。
            </p>
            <button disabled={locked} onClick={downloadJSON}>
              导出结构包
            </button>
            <button
              disabled={locked}
              onClick={() =>
                exportText("空间与时间资料", JSON.stringify(exported, null, 2))
              }
            >
              导出文本副本
            </button>
          </>
        )}
      </details>
      <button
        disabled={locked}
        onClick={() => {
          setDoc(saved?.current?.document ?? blankAtlas);
          setDirty(false);
          setPreview(undefined);
        }}
      >
        放弃未保存布局
      </button>
    </section>
  );
}
