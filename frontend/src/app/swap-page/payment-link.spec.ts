import { describe, expect, it } from "vitest";
import { paymentLink } from "./payment-link";

const ETH_ADDRESS = "0x66f796bdf4514358ee21cBe26BC296fF0A361f7b";
const SOL_ADDRESS = "7Yx3bN5qRkT1sVwZ2mPc8LhJ4gFdSaQeWuXyKkQ9d";
const BTC_ADDRESS = "tb1qjgx204hxfwuse548jc34fjzg6ffq8pvrqwlex4";

describe("payment link for an Ethereum wallet", () => {
  it.each([
    ["0.002", "2000000000000000"],
    ["0.000000000000000001", "1"],
    ["0.000000001", "1000000000"],
    ["0.123456789012345678", "123456789012345678"],
    ["3", "3000000000000000000"],
    ["10", "10000000000000000000"],
    ["99999999999999999999.999999999999999999", "99999999999999999999999999999999999999"],
  ])("asks for %s ETH as a whole number of wei on Sepolia", (amount, wei) => {
    expect(paymentLink("ETH", ETH_ADDRESS, amount)).toBe(`ethereum:${ETH_ADDRESS}@11155111?value=${wei}`);
  });
});

describe("payment link for a Solana wallet", () => {
  it.each(["0.048", "0.000000001", "3", "10", "99999999999999999999.999999999"])("asks for %s SOL as it is written", (amount) => {
    expect(paymentLink("SOL", SOL_ADDRESS, amount)).toBe(`solana:${SOL_ADDRESS}?amount=${amount}`);
  });
});

describe("payment link for a Bitcoin wallet", () => {
  it.each(["0.00008", "0.00000001", "3", "99999999999999999999.99999999"])("asks for %s BTC as it is written, the BIP21 way", (amount) => {
    expect(paymentLink("BTC", BTC_ADDRESS, amount)).toBe(`bitcoin:${BTC_ADDRESS}?amount=${amount}`);
  });
});

describe("payment link for an amount that a wallet could read wrong", () => {
  it.each([
    ["ETH", "0.0000000000000000001"],
    ["SOL", "0.0000000001"],
    ["BTC", "0.000000001"],
    ["BTC", "1e-7"],
    ["BTC", "0,002"],
    ["ETH", "1e-7"],
    ["SOL", "1e-7"],
    ["ETH", "0,002"],
    ["SOL", "0,002"],
    ["SOL", ".5"],
    ["ETH", "-1"],
    ["ETH", ""],
  ] as const)("is not made (%s %s)", (asset, amount) => {
    expect(paymentLink(asset, ETH_ADDRESS, amount)).toBeNull();
  });
});
