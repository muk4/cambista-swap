export function formatAmount(amount: string): string {
  if (!amount.includes(".")) {
    return amount;
  }

  return amount.replace(/\.?0+$/u, "");
}
