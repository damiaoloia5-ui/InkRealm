import type { ResearchChoice } from "./StudioResearchChoice";
export type WorkshopSeed = {
  project_id: string;
  entity: { id: string; name: string; entity_type: string };
  axis: string | null;
  at: number | null;
  chapter: number;
  goal: string;
};
export const unitLabels = {
  title: "标题",
  entry: "为何现在发生",
  participation: "人物参与理由",
  refusal: "拒绝或延期的结果",
  goal: "局部目标",
  setting: "地点与通行、资源限制",
  information: "人物与读者的信息变化",
  relationship: "关系如何通过行动变化",
  cost: "代价",
  success: "成功或部分成功",
  failure: "失败路径",
  exit: "退出与收束",
  mainline: "对主线的作用",
  carry_in: "前文承接",
  carry_out: "后续影响",
  pacing: "篇幅与节奏",
} as const;
export const listLabels = {
  rules: "规则与办法",
  choices: "合理选择",
  action_sequence: "行动顺序",
  assumptions: "新设假定",
  unresolved: "未解决事项",
} as const;
export type Unit = Record<keyof typeof unitLabels, string> &
  Record<keyof typeof listLabels, string[]> & {
    id: string;
    kind: string;
    story_time: {
      axis: string | null;
      start: number | null;
      end: number | null;
      label: string;
    };
    expected_changes: {
      id: string;
      entity_ids: string[];
      condition: string;
      possible_result: string;
      downstream: string;
    }[];
  };
export type WorkshopTask = {
  mode: string;
  operation: string;
  goal: string;
  audience: string;
  story_position: number;
  candidate_count: number;
  seed: number;
  allow_assumptions: boolean;
  parent_id: string | null;
  unit_id: string | null;
  editable_fields: string[];
  locked_fields: string[];
  semantic_locks: string[];
  context_request: Record<string, unknown> | null;
  research_choice: ResearchChoice | null;
  writing_rules_id: string | null;
  preview_depth: number;
};
export type WorkshopOutput = {
  basis_hash: string;
  candidates: Unit[];
  differences: string[];
  impacts: string[];
  warnings: string[];
  no_solution: string;
  possible_steps?: string[];
};
export type WorkshopBasis = {
  basis_hash: string;
  inputs: {
    task: WorkshopTask;
    current_unit: Unit | null;
    context: { gaps: string[] };
  };
};
export type WorkshopVersion = {
  id: string;
  request: { task: WorkshopTask; note: string; call_id: string | null };
  output: WorkshopOutput;
  basis: WorkshopBasis;
  origin: string;
};
export const newTask: WorkshopTask = {
  mode: "free",
  operation: "directions",
  goal: "",
  audience: "小说读者",
  story_position: 1,
  candidate_count: 3,
  seed: 0,
  allow_assumptions: false,
  parent_id: null,
  unit_id: null,
  editable_fields: [],
  locked_fields: [],
  semantic_locks: [],
  context_request: null,
  research_choice: null,
  writing_rules_id: null,
  preview_depth: 1,
};
export function blankUnit(): Unit {
  return {
    title: "",
    entry: "",
    participation: "",
    refusal: "",
    goal: "",
    setting: "",
    information: "",
    relationship: "",
    cost: "",
    success: "",
    failure: "",
    exit: "",
    mainline: "",
    carry_in: "",
    carry_out: "",
    pacing: "",
    rules: [],
    choices: [],
    action_sequence: [],
    assumptions: [],
    unresolved: [],
    id: "unit-" + crypto.randomUUID().slice(0, 8),
    kind: "other",
    story_time: { axis: null, start: null, end: null, label: "未知" },
    expected_changes: [],
  };
}
