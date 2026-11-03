import assert from "node:assert/strict";
import test from "node:test";
import { errorAdvice } from "../src/userFacingError.ts";

test("network failures offer reconnection instead of exposing a stack trace", () => {
  assert.match(errorAdvice("TypeError: Failed to fetch"), /重新打开墨境/);
});
test("conflicts preserve edits and request fresh data rather than a blind retry", () => {
  assert.match(errorAdvice("HTTP 409: stale basis"), /保留当前输入.*最新资料/);
  assert.match(errorAdvice("故事依据已变化"), /避免覆盖/);
});
test("usage and permission failures offer distinct next steps", () => {
  assert.match(errorAdvice("HTTP 429: quota exceeded"), /使用量/);
  assert.match(errorAdvice("HTTP 403: unauthorized"), /确认选项/);
  assert.match(errorAdvice("HTTP 422: invalid input"), /输入范围/);
});
test("unknown errors never imply success or automatic preservation", () => {
  const advice = errorAdvice("unexpected storage failure");
  assert.match(advice, /没有完成/);
  assert.doesNotMatch(advice, /已保存|自动保存|成功/);
});

test("damaged saved tools ask for recovery rather than blaming user input", () => {
  const advice = errorAdvice("已保存的工具资料不完整或无法识别。");
  assert.match(advice, /保留备份/);
  assert.doesNotMatch(advice, /还没填好/);
});
