import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { useWorksheet, safeFileName } from "./authorTools";
import { saveLocalFile } from "./localFiles";
import { studioBase, uid, type StudioState } from "./studio";
import PlainError from "./PlainError";

type Person = {
  id: string;
  name: string;
  x: number;
  y: number;
  entity_id?: string;
};
type Link = { id: string; from: string; to: string; label: string };
type Draft = { nodes: Person[]; links: Link[] };
const empty: Draft = { nodes: [], links: [] };
export default function StudioRelations({
  state,
  onBusy,
}: {
  state: StudioState;
  onBusy: (value: boolean) => void;
}) {
  const [sheetBusy, setSheetBusy] = useState(false);
  const sheet = useWorksheet<Draft>(
    studioBase(state.project),
    "relations",
    empty,
    setSheetBusy,
  );
  const [selected, setSelected] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [label, setLabel] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [working, setWorking] = useState(false);
  useEffect(() => {
    onBusy(sheetBusy || working);
    return () => onBusy(false);
  }, [sheetBusy, working, onBusy]);
  const svg = useRef<SVGSVGElement>(null);
  const node = sheet.value.nodes.find((item) => item.id === selected);
  const points = new Map(sheet.value.nodes.map((item) => [item.id, item]));
  const disabled = !sheet.loaded || sheet.saving || working;
  function changeNode(patch: Partial<Person>) {
    sheet.change({
      ...sheet.value,
      nodes: sheet.value.nodes.map((item) =>
        item.id === selected ? { ...item, ...patch } : item,
      ),
    });
  }
  function add() {
    if (sheet.value.nodes.length >= 40) return;
    const next = {
      id: uid(),
      name: "新人物",
      x: 100 + (sheet.value.nodes.length % 5) * 150,
      y: 80 + Math.floor(sheet.value.nodes.length / 5) * 65,
    };
    sheet.change({ ...sheet.value, nodes: [...sheet.value.nodes, next] });
    setSelected(next.id);
  }
  async function importNames() {
    setWorking(true);
    setError("");
    try {
      const entities = await api<
        { id: string; name: string; entity_type: string }[]
      >(`${studioBase(state.project)}/entities`);
      const candidates = entities.filter(
        (item) =>
          item.entity_type === "character" &&
          !sheet.value.nodes.some((n) => n.entity_id === item.id),
      );
      const chosen = candidates.slice(0, 40 - sheet.value.nodes.length);
      sheet.change({
        ...sheet.value,
        nodes: [
          ...sheet.value.nodes,
          ...chosen.map((item, index) => {
            const at = sheet.value.nodes.length + index;
            return {
              id: uid(),
              entity_id: item.id,
              name: item.name.slice(0, 80),
              x: 100 + (at % 5) * 150,
              y: 80 + Math.floor(at / 5) * 65,
            };
          }),
        ],
      });
      setNotice(
        `加入 ${chosen.length} 个人物名称${candidates.length > chosen.length ? "，其余人物超出本图四十人上限" : ""}。关系请由你填写。`,
      );
    } catch (e) {
      setError(String(e));
    } finally {
      setWorking(false);
    }
  }
  async function exportImage() {
    if (!svg.current) return;
    setWorking(true);
    setError("");
    try {
      const copy = svg.current.cloneNode(true) as SVGSVGElement;
      copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
      copy.setAttribute("width", "820");
      copy.setAttribute("height", "620");
      await saveLocalFile(
        `${safeFileName(state.project.title)}-人物关系草图.svg`,
        new Blob([new XMLSerializer().serializeToString(copy)], {
          type: "image/svg+xml",
        }),
      );
      setNotice("关系草图已加密保存到资料柜。");
    } catch (e) {
      setError(String(e));
    } finally {
      setWorking(false);
    }
  }
  return (
    <section className="studio-panel author-tools" {...sheet.handlers}>
      <h2>人物关系草图</h2>
      <p>
        选中人物，修改名字与位置，再为两个人连线。这里只做构思，不会改动正文或正式故事记忆。
      </p>
      {(error || sheet.error) && <PlainError error={error || sheet.error} />}
      {sheet.error && (
        <button disabled={disabled} onClick={() => void sheet.reload()}>
          重新读取（放弃未保存修改）
        </button>
      )}
      {sheet.notice && <p role="status">{sheet.notice}</p>}
      {notice && <p role="status">{notice}</p>}
      <fieldset disabled={disabled}>
        <legend>人物与连线</legend>
        <div className="author-actions">
          <button disabled={sheet.value.nodes.length >= 40} onClick={add}>
            添加人物
          </button>
          <button
            disabled={sheet.value.nodes.length >= 40}
            onClick={() => void importNames()}
          >
            导入已有角色名称
          </button>
          <button disabled={!sheet.dirty} onClick={() => void sheet.save()}>
            保存关系草图
          </button>
          <button
            disabled={!sheet.value.nodes.length}
            onClick={() => void exportImage()}
          >
            保存关系图副本
          </button>
        </div>
        <label>
          编辑哪个人物
          <select
            value={selected}
            onChange={(e) => setSelected(e.target.value)}
          >
            <option value="">选择人物</option>
            {sheet.value.nodes.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        {node && (
          <div className="author-card">
            <label>
              人物名称
              <input
                maxLength={80}
                value={node.name}
                onChange={(e) => changeNode({ name: e.target.value })}
              />
            </label>
            <label>
              左右位置
              <input
                type="range"
                min={80}
                max={740}
                value={node.x}
                onChange={(e) => changeNode({ x: Number(e.target.value) })}
              />
            </label>
            <label>
              上下位置
              <input
                type="range"
                min={65}
                max={550}
                value={node.y}
                onChange={(e) => changeNode({ y: Number(e.target.value) })}
              />
            </label>
            <button
              onClick={() => {
                sheet.change({
                  nodes: sheet.value.nodes.filter((n) => n.id !== node.id),
                  links: sheet.value.links.filter(
                    (link) => link.from !== node.id && link.to !== node.id,
                  ),
                });
                setSelected("");
              }}
            >
              删除人物及其连线
            </button>
          </div>
        )}
        <div className="author-actions">
          <label>
            关系起点
            <select value={from} onChange={(e) => setFrom(e.target.value)}>
              <option value="">选择人物</option>
              {sheet.value.nodes.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            关系终点
            <select value={to} onChange={(e) => setTo(e.target.value)}>
              <option value="">选择人物</option>
              {sheet.value.nodes.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            关系说明
            <input
              maxLength={80}
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="例如：表面合作，互相提防"
            />
          </label>
          <button
            disabled={
              !points.has(from) ||
              !points.has(to) ||
              from === to ||
              !label.trim() ||
              sheet.value.links.length >= 100
            }
            onClick={() => {
              sheet.change({
                ...sheet.value,
                links: [
                  ...sheet.value.links,
                  { id: uid(), from, to, label: label.trim() },
                ],
              });
              setLabel("");
            }}
          >
            添加连线
          </button>
        </div>
      </fieldset>
      <svg
        ref={svg}
        viewBox="0 0 820 620"
        className="author-relations"
        role="img"
        aria-label="可选择人物的关系草图，另有文字编辑控件"
      >
        <rect width="820" height="620" rx="16" fill="#f6f5ec" />
        <text x="24" y="28" fill="#334d44" fontSize="15">
          人物关系草图 · 构思内容，非正式记忆
        </text>
        {sheet.value.links.map((link) => {
          const a = points.get(link.from),
            b = points.get(link.to);
          if (!a || !b) return null;
          return (
            <g key={link.id}>
              <path
                d={`M${a.x},${a.y} Q${(a.x + b.x) / 2},${(a.y + b.y) / 2 - 35} ${b.x},${b.y}`}
                fill="none"
                stroke="#6b887b"
                strokeWidth="2"
              />
              <text
                x={(a.x + b.x) / 2}
                y={(a.y + b.y) / 2 - 22}
                fill="#3e5f51"
                textAnchor="middle"
                fontSize="12"
              >
                {link.label.slice(0, 18)}
                <title>
                  {a.name} → {b.name}：{link.label}
                </title>
              </text>
            </g>
          );
        })}
        {sheet.value.nodes.map((item) => (
          <g
            key={item.id}
            role="button"
            tabIndex={disabled ? -1 : 0}
            aria-label={`选择人物 ${item.name}`}
            onClick={() => {
              if (!disabled) setSelected(item.id);
            }}
            onKeyDown={(e) => {
              if (!disabled && (e.key === "Enter" || e.key === " ")) {
                e.preventDefault();
                setSelected(item.id);
              }
            }}
          >
            <rect
              x={item.x - 65}
              y={item.y - 20}
              width="130"
              height="40"
              rx="20"
              fill={selected === item.id ? "#285851" : "#dce9dc"}
              stroke="#4e7562"
            />
            <text
              x={item.x}
              y={item.y + 5}
              fill={selected === item.id ? "#ffffff" : "#213c35"}
              textAnchor="middle"
              fontSize="14"
            >
              {item.name.slice(0, 8)}
              <title>{item.name}</title>
            </text>
          </g>
        ))}
      </svg>
      <fieldset disabled={disabled}>
        <legend>连线清单（{sheet.value.links.length}）</legend>
        {sheet.value.links.map((link) => (
          <div key={link.id} className="author-card">
            <label>
              {points.get(link.from)?.name} → {points.get(link.to)?.name}
              <input
                aria-label={`修改关系 ${points.get(link.from)?.name} 到 ${points.get(link.to)?.name}`}
                maxLength={80}
                value={link.label}
                onChange={(e) =>
                  sheet.change({
                    ...sheet.value,
                    links: sheet.value.links.map((item) =>
                      item.id === link.id
                        ? { ...item, label: e.target.value }
                        : item,
                    ),
                  })
                }
              />
            </label>
            <button
              onClick={() =>
                sheet.change({
                  ...sheet.value,
                  links: sheet.value.links.filter(
                    (item) => item.id !== link.id,
                  ),
                })
              }
            >
              删除此连线
            </button>
          </div>
        ))}
      </fieldset>
    </section>
  );
}
