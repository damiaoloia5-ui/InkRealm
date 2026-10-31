import { useMemo, useState, type ReactNode } from "react";

import "./catalog.css";

const PAGE_SIZE = 40;

export default function StudioCatalog<
  T extends { id: string; title: string; position?: number },
>({
  items,
  selectedId,
  label,
  disabled,
  onSelect,
  renderLabel,
}: {
  items: readonly T[];
  selectedId?: string;
  label: string;
  disabled: boolean;
  onSelect: (item: T) => void;
  renderLabel?: (item: T) => ReactNode;
}) {
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(() =>
    Math.floor(
      Math.max(
        0,
        items.findIndex((i) => i.id === selectedId),
      ) / PAGE_SIZE,
    ),
  );
  const filtered = useMemo(() => {
    const search = query.trim().toLocaleLowerCase();
    return search
      ? items.filter((i) =>
          `${i.position ?? ""} ${i.title}`.toLocaleLowerCase().includes(search),
        )
      : items;
  }, [items, query]);
  const pages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const currentPage = Math.min(page, pages - 1);
  const visible = filtered.slice(
    currentPage * PAGE_SIZE,
    (currentPage + 1) * PAGE_SIZE,
  );
  const selected = items.find((i) => i.id === selectedId);
  const controls = items.length > PAGE_SIZE || !!query;
  return (
    <section className="studio-catalog" aria-label={label}>
      {controls && (
        <>
          <label>
            检索{label}
            <input
              disabled={disabled}
              type="search"
              value={query}
              maxLength={200}
              onChange={(e) => {
                setQuery(e.target.value);
                setPage(0);
              }}
              placeholder="名称或章号"
            />
          </label>
          <p aria-live="polite">
            {filtered.length} / {items.length} 条 · 第 {currentPage + 1} /{" "}
            {pages} 页
          </p>
          {selected && (
            <p>
              当前：{selected.title}{" "}
              <button
                disabled={disabled}
                onClick={() => {
                  setQuery("");
                  setPage(
                    Math.floor(
                      items.findIndex((i) => i.id === selected.id) / PAGE_SIZE,
                    ),
                  );
                }}
              >
                定位当前{label}
              </button>
            </p>
          )}
        </>
      )}
      <div className="studio-catalog-items">
        {visible.map((item) => (
          <button
            key={item.id}
            className={item.id === selectedId ? "selected" : ""}
            aria-current={item.id === selectedId ? "true" : undefined}
            disabled={disabled}
            onClick={() => onSelect(item)}
          >
            {renderLabel ? renderLabel(item) : item.title}
          </button>
        ))}
      </div>
      {controls && (
        <div className="studio-catalog-pages">
          <button
            disabled={disabled || currentPage === 0}
            onClick={() => setPage(currentPage - 1)}
          >
            {label}上一页
          </button>
          <button
            disabled={disabled || currentPage + 1 >= pages}
            onClick={() => setPage(currentPage + 1)}
          >
            {label}下一页
          </button>
          {!filtered.length && <p>没有匹配项。修改检索条件可查看其他记录。</p>}
        </div>
      )}
    </section>
  );
}
