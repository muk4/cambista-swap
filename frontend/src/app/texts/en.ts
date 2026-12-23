import type { Limits } from "../swap-form/limits";

export const en = {
  languageSwitch: "Language",
  testNetwork: { lead: "", word: "Test", rest: " network: coins have no value" },
  serverStarting: "The server is starting, this can take up to a minute.",
  swapForm: {
    title: "New swap",
    youSend: "You send",
    youGet: "You get",
    assetSent: "Asset you send",
    assetReceived: "Asset you get",
    rate: "Rate",
    floating: (fee: string): string => `Floating, ${fee}% fee`,
    fixed: (fee: string): string => `Fixed, ${fee}% fee`,
    limits: (limits: Limits, asset: string): string =>
      `From ${limits.minimum} to ${limits.maximum} ${asset} (${limits.minimumUsd}-${limits.maximumUsd} USD)`,
  },
};

export type Dictionary = typeof en;
