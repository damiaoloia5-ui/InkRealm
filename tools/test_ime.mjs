import assert from "node:assert/strict";
import test from "node:test";
import { CompositionTracker } from "../src/ime.ts";

test("floating Windows candidates protect keyup-only letters until committed", () => {
  const ime = new CompositionTracker();
  ime.up({ key: "n" });
  assert.equal(ime.pending, true);
  ime.up({ key: "i" });
  assert.equal(ime.pending, true);
  ime.input(false);
  ime.up({ key: " " });
  assert.equal(ime.pending, false);
});
test("Escape cancels a floating candidate even when IME consumes keydown", () => {
  const ime = new CompositionTracker();
  ime.up({ key: "n" });
  ime.up({ key: "Escape" });
  assert.equal(ime.pending, false);
});
test("ordinary English and modified shortcuts do not trigger composition", () => {
  const ime = new CompositionTracker();
  for (const key of ["n", "i", "A"]) {
    ime.down({ key });
    ime.input(false);
    ime.up({ key });
    assert.equal(ime.pending, false);
  }
  for (const modifier of ["ctrlKey", "altKey", "metaKey"]) {
    ime.up({ key: "n", [modifier]: true });
    assert.equal(ime.pending, false);
  }
  ime.up({ key: "Shift" });
  assert.equal(ime.pending, false);
});
test("native composition remains protected until compositionend", () => {
  const ime = new CompositionTracker();
  ime.start();
  ime.input(true);
  ime.input(false);
  assert.equal(ime.pending, true);
  ime.end();
  assert.equal(ime.pending, false);
});
test("consumed Backspace does not incorrectly unlock an unfinished candidate", () => {
  const ime = new CompositionTracker();
  ime.up({ key: "n" });
  ime.up({ key: "Backspace" });
  assert.equal(ime.pending, true);
  ime.down({ key: "Escape" });
  assert.equal(ime.pending, false);
});

test("native commit preserves a held key until its final keyup", () => {
  const ime = new CompositionTracker();
  ime.down({ key: "n" });
  ime.start();
  ime.end();
  ime.input(false);
  ime.up({ key: "n" });
  assert.equal(ime.pending, false);
});

test("focus loss discards stale key pairing before the next floating candidate", () => {
  const ime = new CompositionTracker();
  ime.down({ key: "n" });
  ime.blur();
  ime.up({ key: "n" });
  assert.equal(ime.pending, true);
});

test("focus loss does not release native or floating uncommitted input", () => {
  for (const native of [false, true]) {
    const ime = new CompositionTracker();
    if (native) ime.start();
    else ime.up({ key: "n" });
    ime.blur();
    assert.equal(ime.pending, true);
    ime.end();
    assert.equal(ime.pending, false);
  }
});
