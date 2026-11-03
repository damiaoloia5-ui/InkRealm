import assert from "node:assert/strict";
import test from "node:test";
import { worksheetSnapshot } from "../src/worksheetSnapshot.ts";

test("incomplete saved market data is rejected before it can replace the renderable form", () => {
  const defaults = { boards: [], references: [], idea: "" };
  const saved = { revision: 1, content: { idea: "保留这份构思" } };
  const before = JSON.stringify(saved);
  assert.throws(() => worksheetSnapshot(saved, defaults), /已保存的工具资料/);
  assert.equal(JSON.stringify(saved), before);
});

test("new forms use defaults while complete saved forms keep revision and all optional data", () => {
  const defaults = { boards: [], references: [], idea: "" };
  assert.deepEqual(worksheetSnapshot({ revision: 0, content: {} }, defaults), {
    revision: 0,
    content: defaults,
  });
  const saved = {
    revision: 4,
    content: {
      ...defaults,
      idea: "旧稿",
      draft: { input: "未整理笔记" },
      future: "保留扩展字段",
    },
  };
  assert.deepEqual(worksheetSnapshot(saved, defaults), saved);
});

test("invalid envelopes and required field types never replace a safe form", () => {
  const defaults = { boards: [], references: [], idea: "" };
  for (const saved of [
    null,
    [],
    { revision: -1, content: {} },
    { revision: "1", content: {} },
    { revision: 0, content: { idea: "未编号的旧稿" } },
    { revision: 1, content: [] },
    { revision: 1, content: { ...defaults, boards: null } },
    { revision: 1, content: { ...defaults, references: {} } },
    { revision: 1, content: { ...defaults, idea: 12 } },
  ]) {
    assert.throws(() => worksheetSnapshot(saved, defaults), /已保存的工具资料/);
  }
});
