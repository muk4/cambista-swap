import { offer } from "../api/schema";
import type { Swap } from "../swaps";

const written = /^(\d+)(?:\.(\d+))?$/u;

function inSmallestUnits(amount: string, decimals: number): string | null {
  const [, whole, fraction = ""] = written.exec(amount) ?? [];

  return whole === undefined || fraction.length > decimals ? null : BigInt(whole + fraction.padEnd(decimals, "0")).toString();
}

export function paymentLink(asset: Swap["deposit_asset"], address: string, amount: string): string | null {
  switch (asset) {
    case "BTC":
      return inSmallestUnits(amount, offer.networks.BTC.decimals) === null ? null : `bitcoin:${address}?amount=${amount}`;
    case "ETH": {
      const wei = inSmallestUnits(amount, offer.networks.ETH.decimals);

      return wei === null ? null : `ethereum:${address}@${offer.ethereumChainId}?value=${wei}`;
    }
    case "SOL":
      return inSmallestUnits(amount, offer.networks.SOL.decimals) === null ? null : `solana:${address}?amount=${amount}`;
  }
}
