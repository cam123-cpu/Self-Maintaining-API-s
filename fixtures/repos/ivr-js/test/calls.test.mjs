import assert from "node:assert/strict";
import { test } from "node:test";

import "./setup.mjs";

const { default: calls } = await import("../src/calls.js");
const { default: screen } = await import("../src/screen.js");

test("welcome", () => {
  assert.equal(calls.welcome("Zoë"), 'Grüezi<emphasis level="moderate">Zoë</emphasis><break time="500ms"/>');
});

test("order code", () => {
  assert.equal(calls.orderCode("A7"), 'Code:<say-as interpret-as="characters">A7</say-as>');
});

test("the screen is ours", () => {
  assert.equal(screen.heading("Tee"), "*Tee*");
});
