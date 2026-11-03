import { useRef, useState } from "react";
import { ArrowUpRight, LayoutGrid, Search, X } from "lucide-react";
import { workspaceTools, type StudioTab } from "./WorkflowGuide";

export default function ToolNavigator({
  tab,
  onSelect,
  locked,
  hasProject,
}: {
  tab: StudioTab;
  onSelect: (tab: StudioTab) => void;
  locked: boolean;
  hasProject: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("全部");
  const current = workspaceTools
    .flatMap((group) => [...group.tools])
    .find(([key]) => key === tab);
  const groups = workspaceTools.map((group) => ({
    ...group,
    tools: group.tools.filter(
      ([, label]) =>
        (category === "全部" || category === group.label) &&
        (label + group.label).includes(query.trim()),
    ),
  }));
  function close() {
    dialog.current?.close();
    trigger.current?.focus();
  }
  function choose(next: StudioTab) {
    if (locked || (!hasProject && next !== "backup")) return;
    onSelect(next);
    close();
  }
  return (
    <>
      <div className="tool-location">
        <span>
          <small>创作室</small>
          <i>/</i>
          <strong>{current?.[1] ?? "今天做什么"}</strong>
        </span>
        <button
          ref={trigger}
          className="tool-picker-trigger"
          onClick={() => {
            setQuery("");
            setCategory("全部");
            dialog.current?.showModal();
            search.current?.focus();
          }}
        >
          <LayoutGrid size={16} />
          全部创作工具
        </button>
      </div>
      <dialog
        className="tool-picker"
        ref={dialog}
        onCancel={(event) => {
          event.preventDefault();
          close();
        }}
        onClick={(event) => {
          if (event.target === event.currentTarget) {
            const box = event.currentTarget.getBoundingClientRect();
            if (
              event.clientX < box.left ||
              event.clientX > box.right ||
              event.clientY < box.top ||
              event.clientY > box.bottom
            )
              close();
          }
        }}
        aria-labelledby="tool-picker-title"
      >
        <header>
          <div>
            <small>你的创作工具箱</small>
            <h2 id="tool-picker-title">接下来，想做什么？</h2>
          </div>
          <button onClick={close} aria-label="关闭工具选择">
            <X size={20} />
          </button>
        </header>
        <label className="tool-search">
          <Search size={18} />
          <input
            ref={search}
            aria-label="搜索创作工具"
            placeholder="搜索工具，如：书名、润色、备份"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <div className="tool-picker-layout">
          <nav aria-label="工具分类">
            {["全部", ...workspaceTools.map((group) => group.label)].map(
              (name) => (
                <button
                  key={name}
                  aria-pressed={category === name}
                  onClick={() => setCategory(name)}
                >
                  {name}
                </button>
              ),
            )}
          </nav>
          <div className="tool-results" aria-label="创作工具">
            {locked && (
              <p role="status">
                请先保存当前修改，或等待正在进行的操作结束，再切换工具。
              </p>
            )}
            {!hasProject && (
              <p>先在左侧选一本书，即可使用创作工具；备份可以直接打开。</p>
            )}
            {groups
              .filter((group) => group.tools.length)
              .map((group) => (
                <section key={group.label}>
                  <h3>{group.label}</h3>
                  <div>
                    {group.tools.map(([key, label]) => (
                      <button
                        key={key}
                        aria-current={tab === key ? "page" : undefined}
                        disabled={locked || (!hasProject && key !== "backup")}
                        onClick={() => choose(key)}
                      >
                        <span>{label}</span>
                        {tab === key ? (
                          <small>当前</small>
                        ) : (
                          <ArrowUpRight size={14} />
                        )}
                      </button>
                    ))}
                  </div>
                </section>
              ))}
            {!groups.some((group) => group.tools.length) && (
              <p role="status">没有找到这个工具。试试“正文”“人物”或“备份”。</p>
            )}
          </div>
        </div>
      </dialog>
    </>
  );
}
