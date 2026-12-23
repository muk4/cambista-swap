import { offer } from "./api/schema";

export function formatAmount(amount: string): string {
  if (!amount.includes(".")) {
    return amount;
  }

  return amount.replace(/\.?0+$/u, "");
}

const typedAmount = new RegExp(`^(\\d{0,${offer.amountDigits.whole}})(?:\\.(\\d{0,${offer.amountDigits.fraction}}))?$`, "u");

export function withDots(typed: string): string {
  return typed.replaceAll(",", ".");
}

export function readAmount(typed: string): string | undefined {
  const [, whole = "", fraction = ""] = typedAmount.exec(typed.trim()) ?? [];

  if (whole === "" && fraction === "") {
    return;
  }

  return fraction === "" ? whole : `${whole || "0"}.${fraction}`;
}

export function shortenAmount(amount: string, digits: number): string {
  const [whole = "0", fraction = ""] = amount.split(".");
  const leadingZeros = fraction.length - fraction.replace(/^0+/u, "").length;
  const kept = whole === "0" ? leadingZeros + digits : Math.max(digits - whole.length, 0);

  const cut = fraction.slice(0, kept);

  return cut === "" ? whole : formatAmount(`${whole}.${cut}`);
}
