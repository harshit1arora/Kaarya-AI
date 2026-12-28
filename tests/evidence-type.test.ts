import { test } from "node:test";
import assert from "node:assert/strict";
import { evidenceType } from "../lib/evidence-type";

const step = (...types: string[]) => ({
  id: "s",
  evidenceRequired: types.map((type) => ({ type, label: type, min: 1 })),
});
const have = (type: string, extra = {}) => ({ stepId: "s", type, status: "ready", quality: "good", ...extra });

test("a photographed paper record counts as the document a step needs", () => {
  assert.equal(evidenceType("image/jpeg", step("document"), []), "document");
  assert.equal(evidenceType("image/jpeg", step("form"), []), "form");
  assert.equal(evidenceType("application/pdf", step("document"), []), "document");
});
test("photos stay photos unless only a document is missing", () => {
  assert.equal(evidenceType("image/png", step("photo"), []), "photo");
  assert.equal(evidenceType("image/png", step(), []), "photo");
  assert.equal(evidenceType("image/png", undefined, []), "photo");
  assert.equal(evidenceType("image/png", step("photo", "document"), []), "photo");
  assert.equal(evidenceType("image/png", step("photo", "document"), [have("photo")]), "document");
  assert.equal(evidenceType("image/png", step("document"), [have("document")]), "photo");
});
test("a blurred or replaced source does not satisfy the step", () => {
  assert.equal(evidenceType("image/png", step("document"), [have("document", { quality: "blurred" })]), "document");
  assert.equal(evidenceType("image/png", step("photo", "document"), [have("photo", { supersededBy: "E2" })]), "photo");
});
