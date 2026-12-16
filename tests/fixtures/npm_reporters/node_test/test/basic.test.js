const assert = require("node:assert");
const { describe, test, before } = require("node:test");
test("adds", () => {
  assert.strictEqual(1 + 1, 2);
});
test("fails", () => {
  assert.strictEqual(1 + 1, 3);
});
test.skip("skipped", () => {});
test.todo("later");
describe("outer", () => {
  describe("inner", () => {
    test("deep", () => {
      assert.ok(true);
    });
  });
  test("same name", () => {});
  test("same name", () => {
    throw new Error("second one fails");
  });
});
describe("hooked", () => {
  before(() => {
    throw new Error("hook fails");
  });
  test("never runs", () => {});
});
test("with subtests", async (t) => {
  await t.test("child", () => {});
});
