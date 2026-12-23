import { describe, expect, it } from "vitest";
import { shortenAddress } from "./address";

describe("shortening an address", () => {
  it.each([
    ["0x04dC8c1b3F1fA5f1b1C7e2B3d4E5f60718293a050", "0x04dC...a050"],
    ["7Yx3bN5qRkT1sVwZ2mPc8LhJ4gFdSaQeWuXyKkQ9d", "7Yx3...kQ9d"],
    ["memory-1", "memory-1"],
  ])("shows the beginning and the end of %s", (address, short) => {
    expect(shortenAddress(address)).toBe(short);
  });
});
