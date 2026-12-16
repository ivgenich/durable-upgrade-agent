const assert = require("node:assert");
it("adds", () => {
  assert.strictEqual(1 + 1, 2);
});
it("fails", () => {
  assert.strictEqual(1 + 1, 3);
});
it.skip("skipped", () => {});
it("later");
describe("outer", () => {
  describe("inner", () => {
    it("deep", () => {
      assert.ok(true);
    });
  });
  it("same name", () => {});
  it("same name", () => {
    throw new Error("second one fails");
  });
});
describe("hooked", () => {
  before(() => {
    throw new Error("hook fails");
  });
  it("never runs", () => {});
});
