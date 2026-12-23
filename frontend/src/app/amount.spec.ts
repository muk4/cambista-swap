import { describe, expect, it } from "vitest";
import { formatAmount } from "./amount";

describe("formatAmount", () => {
  it.each([
    ["0.002", "0.002"],
    ["0.00200000", "0.002"],
    ["10.00", "10"],
    ["100", "100"],
    ["0.000000000000000001", "0.000000000000000001"],
    ["12345.6", "12345.6"],
  ])("writes %s as %s, with a dot and no padding", (amount, shown) => {
    expect(formatAmount(amount)).toBe(shown);
  });
});
