import { type components, offer } from "../api/schema";
import type { Dictionary } from "../texts/en";
import type { AssetCode, Shortage } from "./quotes";

type ErrorBody = components["schemas"]["ErrorBody"];

export type Refusal =
  | { code: "BOT_CHECK" | "EXAMPLE_LIMIT" | "NO_ANSWER" | "RATE_LIMITED" | "SWAP_LIMIT" }
  | { code: "PROVIDER_DOWN"; asset: AssetCode }
  | { code: "NO_LIQUIDITY"; shortage: Shortage };

export function knownRefusal(downNetwork: string | null | undefined, shortage: Shortage | null): Refusal | null {
  if (downNetwork) {
    return { code: "PROVIDER_DOWN", asset: downNetwork as AssetCode };
  }

  return shortage && { code: "NO_LIQUIDITY", shortage };
}

export function refusalFrom(body: Partial<ErrorBody> | null): Refusal {
  const { asset = "", maximum = null } = body?.params ?? {};

  switch (body?.code) {
    case "BOT_CHECK":
    case "EXAMPLE_LIMIT":
    case "RATE_LIMITED":
    case "SWAP_LIMIT":
      return { code: body.code };
    case "PROVIDER_DOWN":
      return { code: "PROVIDER_DOWN", asset: asset as AssetCode };
    case "NO_LIQUIDITY":
      return { code: "NO_LIQUIDITY", shortage: { asset, maximum } };
    default:
      return { code: "NO_ANSWER" };
  }
}

export function refusalText(refusal: Refusal | null, texts: Dictionary, isServerStarting: boolean, deposit: AssetCode): string {
  switch (refusal?.code) {
    case "RATE_LIMITED":
      return texts.tooManyAttempts;
    case "PROVIDER_DOWN":
      return texts.swapOrder.providerDown(offer.networks[refusal.asset].chain);
    case "BOT_CHECK":
      return texts.swapOrder.botCheck;
    case "NO_ANSWER":
      return isServerStarting ? "" : texts.serverStarting;
    case "SWAP_LIMIT":
      return texts.swapOrder.swapLimit;
    case "EXAMPLE_LIMIT":
      return texts.example.used;
    case "NO_LIQUIDITY": {
      const { asset, maximum } = refusal.shortage;

      return maximum === null ? texts.swapOrder.outOfFunds(asset) : texts.swapOrder.notEnoughFunds(asset, `${maximum} ${deposit}`);
    }
    default:
      return "";
  }
}
