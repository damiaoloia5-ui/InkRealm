import type { StudioTab } from "./WorkflowGuide";
export const authorJourneys: {
  title: string;
  hint: string;
  steps: { tab: StudioTab; label: string }[];
}[] = [
  {
    title: "构思这本书",
    hint: "从一个想法，走到可以动笔。",
    steps: [
      { tab: "workshop", label: "想故事" },
      { tab: "plan-map", label: "看大纲" },
      { tab: "book-copy", label: "起名写简介" },
      { tab: "write", label: "写第一章" },
    ],
  },
  {
    title: "我要继续写",
    hint: "接上已有故事，写好下一章。",
    steps: [
      { tab: "write", label: "打开章节" },
      { tab: "run", label: "写下一幕" },
      { tab: "refine", label: "按需润色" },
      { tab: "memory", label: "更新故事记忆" },
    ],
  },
  {
    title: "我要修改",
    hint: "听一遍，再处理读着不顺的地方。",
    steps: [
      { tab: "listen", label: "听书找问题" },
      { tab: "refine", label: "尝试润色" },
      { tab: "write", label: "确认改稿" },
      { tab: "submission", label: "整理投稿" },
    ],
  },
  {
    title: "我要研究一本书",
    hint: "从参考作品里学到可用的方法。",
    steps: [
      { tab: "research", label: "导入并拆书" },
      { tab: "market", label: "对照参考书" },
      { tab: "workshop", label: "设计新故事" },
    ],
  },
];
export default function CreatorStart({
  onChoose,
  disabled,
  title,
  hasChapters,
}: {
  onChoose: (index: number) => void;
  disabled: boolean;
  title?: string;
  hasChapters: boolean;
}) {
  return (
    <section className="creator-start">
      <header className="creator-welcome">
        <div><small>你的创作时间</small><h2>从这一步开始</h2></div>
        <p>{title ? <>正在创作 <strong>{title}</strong></> : "选一本作品，让故事接着发生。"}</p>
      </header>
      <div className="creator-goals">
        {authorJourneys.map((item, index) => (
          <button
            data-primary={index === (hasChapters ? 1 : 0)}
            key={item.title}
            disabled={disabled}
            onClick={() => onChoose(index)}
          >
            <span className="goal-index" aria-hidden="true">{index === 1 ? (hasChapters ? "继续你的故事" : "从第一句开始") : ["新的灵感", "", "打磨文字", "寻找写法"][index]}</span>
            <strong>{index === 1 && !hasChapters ? "直接写第一章" : item.title}</strong>
            <span>{index === 1 && !hasChapters ? "已有想法，可以直接动笔，不必先做大纲。" : item.hint}</span>
            <small>{index === 1 && !hasChapters ? "建立章节 → 写下开头 → 保存草稿" : item.steps.map((s) => s.label).join(" → ")}</small>
          </button>
        ))}
      </div>
    </section>
  );
}
