import test from "node:test";
import assert from "node:assert/strict";
import { wordsToNumbers } from "../lib/nlu";

test("spoken thousands become one number", () => {
  assert.equal(wordsToNumbers("reading is four thousand five hundred"), "reading is 4500");
  assert.equal(wordsToNumbers("one thousand nine hundred and eighty hours"), "1980 hours");
  assert.equal(wordsToNumbers("reading is 4,500"), "reading is 4500");
});
