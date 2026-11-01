import type { Unit } from "./workshop";
export type Project = {
  id: string;
  title: string;
  branch_id: string;
  active_revision: number;
};
export type Direction = {
  id: string;
  title: string;
  premise: string;
  reader_promise: string;
  central_conflict: string;
  emotional_cost: string;
};
export type Arc = {
  id: string;
  title: string;
  narrative: string;
  turning_points: string[];
};
export type ChapterOutline = {
  id: string;
  position: number;
  arc_id: string;
  title: string;
  narrative: string;
  scene_beats: string[];
  depends_on: string[];
};
export type LongformOutline = {
  volumes: {
    id: string;
    title: string;
    narrative: string;
    first_position: number;
    last_position: number;
    arc_ids: string[];
  }[];
  subplots: {
    id: string;
    title: string;
    throughline: string;
    triggers: {
      chapter_id: string;
      condition: string;
      consequence: string;
      setup_chapter_ids: string[];
    }[];
  }[];
};
export type PlanContent = {
  title: string;
  audience: string;
  directions: Direction[];
  chosen_direction_id: string | null;
  arcs: Arc[];
  chapters: ChapterOutline[];
  protected_constraints: string[];
  unresolved: string[];
  longform?: LongformOutline | null;
  story_units?:
    { version_id: string; unit: Unit; chapter_ids: string[] }[] | null;
  adaptation_notes?:
    | {
        release_id: string;
        case_id: string;
        mechanism_used: string;
        original_change: string;
        limitation: string;
      }[]
    | null;
};
export type PlanVersion = {
  id: string;
  parent_id: string | null;
  content_hash: string;
  created_at: string;
  content: PlanContent;
  narrative_view: string;
};
export type PlanState = {
  revision: number;
  version_id: string | null;
  manuscript_revision: number;
  selected: PlanVersion | null;
};
export type PlanListing = {
  state: PlanState;
  versions: Pick<
    PlanVersion,
    "id" | "parent_id" | "content_hash" | "created_at"
  >[];
};
export type WorkspaceStatus = {
  state: "ready" | "not_initialized" | "needs_attention";
  message?: string;
};
export const id = () => crypto.randomUUID().replaceAll("-", "");
export const nodeId = (kind: string) => `${kind}-${id().slice(0, 12)}`;
export const emptyDirection = (): Direction => ({
  id: nodeId("direction"),
  title: "",
  premise: "",
  reader_promise: "",
  central_conflict: "",
  emotional_cost: "",
});
export const emptyPlan = (title: string): PlanContent => ({
  title,
  audience: "",
  directions: [emptyDirection()],
  chosen_direction_id: null,
  arcs: [],
  chapters: [],
  protected_constraints: [],
  unresolved: [],
});
export function planProblem(plan: PlanContent): string | undefined {
  const fields: [string, string, number][] = [
    ["规划标题", plan.title, 200],
    ["目标读者", plan.audience, 4000],
  ];
  plan.directions.forEach((d, index) => {
    for (const [key, label] of [
      ["title", "名称"],
      ["premise", "前提"],
      ["reader_promise", "读者承诺"],
      ["central_conflict", "冲突"],
      ["emotional_cost", "情绪代价"],
    ] as const)
      fields.push([
        `方向 ${index + 1} 的${label}`,
        d[key],
        key === "title" ? 200 : 4000,
      ]);
  });
  plan.arcs.forEach((arc, index) => {
    fields.push(
      [`事件弧 ${index + 1} 的名称`, arc.title, 200],
      [`事件弧 ${index + 1} 的总纲`, arc.narrative, 4000],
    );
    arc.turning_points.forEach((text) =>
      fields.push([`事件弧 ${index + 1} 的转折`, text, 4000]),
    );
  });
  plan.chapters.forEach((chapter) => {
    fields.push(
      [`第 ${chapter.position} 章标题`, chapter.title, 200],
      [`第 ${chapter.position} 章变化`, chapter.narrative, 4000],
    );
    chapter.scene_beats.forEach((text) =>
      fields.push([`第 ${chapter.position} 章场景任务`, text, 4000]),
    );
  });
  [...plan.protected_constraints, ...plan.unresolved].forEach((text) =>
    fields.push(["约定或待决定事项", text, 4000]),
  );
  plan.longform?.volumes.forEach((v) =>
    fields.push(["卷名", v.title, 200], ["卷总纲", v.narrative, 4000]),
  );
  plan.longform?.subplots.forEach((s) => {
    fields.push(["支线名称", s.title, 200], ["支线走向", s.throughline, 4000]);
    s.triggers.forEach((t) =>
      fields.push(
        ["触发条件", t.condition, 4000],
        ["触发后果", t.consequence, 4000],
      ),
    );
  });
  const invalid = fields.find(
    ([, text, limit]) => !text.trim() || text.length > limit,
  );
  if (invalid)
    return `请填写${invalid[0]}，且不超过 ${invalid[2]} 字；分行列表请去掉空白行。`;
}
export function readablePlan(plan: PlanContent) {
  const blocks = [plan.title, `读者：${plan.audience}`];
  plan.directions.forEach((d) =>
    blocks.push(
      `${d.title}${d.id === plan.chosen_direction_id ? "（规划中的方向）" : "（待作者选用）"}\n${d.premise}\n读者承诺：${d.reader_promise}\n核心冲突：${d.central_conflict}\n情绪代价：${d.emotional_cost}`,
    ),
  );
  plan.arcs.forEach((arc) => {
    blocks.push(
      `${arc.title}\n${arc.narrative}\n${arc.turning_points.join("\n")}`,
    );
    plan.chapters
      .filter((c) => c.arc_id === arc.id)
      .forEach((c) =>
        blocks.push(
          `第 ${c.position} 章 ${c.title}\n${c.narrative}\n${c.scene_beats.join("\n")}`,
        ),
      );
  });
  plan.longform?.volumes.forEach((v) =>
    blocks.push(
      `卷：${v.title}（第 ${v.first_position}–${v.last_position} 章，规划）\n${v.narrative}`,
    ),
  );
  plan.longform?.subplots.forEach((s) => {
    blocks.push(`支线：${s.title}\n${s.throughline}`);
    s.triggers.forEach((t) =>
      blocks.push(
        `拟在第 ${plan.chapters.find((c) => c.id === t.chapter_id)?.position ?? "?"} 章触发：${t.condition}\n预期后果：${t.consequence}`,
      ),
    );
  });
  if (plan.protected_constraints.length)
    blocks.push(`锁定约束\n${plan.protected_constraints.join("\n")}`);
  if (plan.unresolved.length)
    blocks.push(`待决定\n${plan.unresolved.join("\n")}`);
  return blocks.join("\n\n");
}
