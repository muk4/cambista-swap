import { InjectionToken } from "@angular/core";
import { offer } from "../api/schema";
import { config } from "../config";
import type { AssetCode } from "./quotes";

export function offeredAssets(isBitcoinOn: boolean): readonly AssetCode[] {
  return offer.assets.filter((asset) => asset !== "BTC" || isBitcoinOn);
}

export function faucetAssets(isBitcoinOn: boolean): readonly AssetCode[] {
  return offeredAssets(isBitcoinOn).filter((asset) => offer.faucetAssets.some((given) => given === asset));
}

export const IS_BITCOIN_ON = new InjectionToken<boolean>("Is Bitcoin on", {
  providedIn: "root",
  factory: () => config.isBitcoinOn,
});
