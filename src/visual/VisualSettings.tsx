import { X } from "lucide-react";
import type { VisualPreferences } from "./preferences";

export default function VisualSettings({
  value,
  update,
  storageFailed,
  onClose,
}: {
  value: VisualPreferences;
  update: (patch: Partial<VisualPreferences>) => void;
  storageFailed: boolean;
  onClose: () => void;
}) {
  return (
    <div className="modal-scrim">
      <section
        className="dialog visual-settings"
        role="dialog"
        aria-modal="true"
        aria-labelledby="visual-title"
      >
        <button
          className="dialog-close icon-button"
          aria-label="关闭视觉设置"
          onClick={onClose}
        >
          <X size={20} />
        </button>
        <span className="eyebrow">光影与纸面</span>
        <h2 id="visual-title">让空间适合你。</h2>
        <label className="field-label">
          动态效果
          <select
            value={value.motion}
            onChange={(e) =>
              update({ motion: e.target.value as VisualPreferences["motion"] })
            }
          >
            <option value="system">跟随系统</option>
            <option value="reduced">减少动态效果</option>
            <option value="full">完整动态效果</option>
          </select>
        </label>
        <label className="field-label">
          陈列画质
          <select
            value={value.quality}
            onChange={(e) =>
              update({
                quality: e.target.value as VisualPreferences["quality"],
              })
            }
          >
            <option value="balanced">均衡 · 立体书库</option>
            <option value="immersive">细腻 · 更高像素密度</option>
            <option value="flat">平面 · 轻量陈列</option>
          </select>
        </label>
        <label className="field-label">
          阅读纸面
          <select
            value={value.reading}
            onChange={(e) =>
              update({
                reading: e.target.value as VisualPreferences["reading"],
              })
            }
          >
            <option value="paper">暖纸</option>
            <option value="dark">夜读</option>
          </select>
        </label>
        <label className="field-label">
          正文字号 <output>{value.fontSize} px</output>
          <input
            aria-label="正文字号"
            type="range"
            min="16"
            max="28"
            step="1"
            value={value.fontSize}
            onChange={(e) => update({ fontSize: Number(e.target.value) })}
          />
        </label>
        <p className="note" role="status">
          {storageFailed
            ? "此浏览器无法保存偏好，设置仅在当前窗口有效。"
            : "即时生效，保存在本机。系统减效始终可一键恢复。"}
        </p>
        <button
          className="outline full"
          onClick={() =>
            update({
              motion: "system",
              quality: "balanced",
              reading: "paper",
              fontSize: 18,
            })
          }
        >
          恢复默认
        </button>
      </section>
    </div>
  );
}
