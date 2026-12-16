import { beforeAll, describe, expect, test } from "vitest";
test("adds", () => {
  expect(1 + 1).toBe(2);
});
test("fails", () => {
  expect(1 + 1).toBe(3);
});
test.skip("skipped", () => {});
test.todo("later");
describe("outer", () => {
  describe("inner", () => {
    test("deep", () => {
      expect(true).toBe(true);
    });
  });
  test("same name", () => {});
  test("same name", () => {
    throw new Error("second one fails");
  });
});
describe("hooked", () => {
  beforeAll(() => {
    throw new Error("hook fails");
  });
  test("never runs", () => {});
});
