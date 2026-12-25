import { InjectionToken } from "@angular/core";
import { offer } from "../api/schema";
import { config } from "../config";
import type { AssetCode } from "./quotes";

export function offeredAssets(isBitcoinOn: boolean): readonly AssetCode[] {
  return offer.assets.filter((asset) => asset !== "BTC" || isBitcoinOn);
}

export const IS_BITCOIN_ON = new InjectionToken<boolean>("Is Bitcoin on", {
  providedIn: "root",
  factory: () => config.isBitcoinOn,
});
