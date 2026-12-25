import type { AssetCode } from "../swap-form/quotes";

interface TextsByAsset {
  bitcoin: string;
  ethereum: string;
  solana: string;
}

export function byAsset(asset: AssetCode, texts: TextsByAsset): string {
  switch (asset) {
    case "BTC":
      return texts.bitcoin;
    case "ETH":
      return texts.ethereum;
    case "SOL":
      return texts.solana;
  }
}
