import { describe, expect, it } from "vitest";
import { formatAmount, readAmount, shortenAmount, withDots } from "./amount";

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

describe("withDots", () => {
  it.each([
    ["0,002", "0.002"],
    ["1,000,5", "1.000.5"],
    ["0.002", "0.002"],
  ])("turns %s into %s", (typed, shown) => {
    expect(withDots(typed)).toBe(shown);
  });
});

describe("readAmount", () => {
  it.each([
    ["0.002", "0.002"],
    ["5.", "5"],
    [".5", "0.5"],
    [" 2 ", "2"],
  ])("reads %s as %s", (typed, amount) => {
    expect(readAmount(typed)).toBe(amount);
  });

  it.each(["", " ", ".", "abc", "1e5", "-1", "1.000.5", "0,5", "1".repeat(21), `0.${"1".repeat(19)}`])("reads nothing from %j", (typed) => {
    expect(readAmount(typed)).toBeUndefined();
  });
});

describe("shortenAmount", () => {
  it.each([
    ["0.038138371586574630", "0.0381383"],
    ["0.127943999", "0.127943"],
    ["0.002088", "0.002088"],
    ["12.3456789", "12.3456"],
    ["1234567.89", "1234567"],
    ["0.100000000", "0.1"],
    ["5", "5"],
  ])("cuts %s to %s without ever rounding up", (amount, shown) => {
    expect(shortenAmount(amount, 6)).toBe(shown);
  });
});
