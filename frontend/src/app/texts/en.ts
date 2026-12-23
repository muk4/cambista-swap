import type { Limits } from "../swap-form/limits";

export const en = {
  languageSwitch: "Language",
  testNetwork: { lead: "", word: "Test", rest: " network: coins have no value" },
  serverStarting: "The server is starting, this can take up to a minute.",
  tooManyAttempts: "Too many attempts. Try again in a minute.",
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
  swapOrder: {
    payoutAddress: (network: string): string => `Payout address, ${network}`,
    refundAddress: (network: string): string => `Refund address, ${network}`,
    refundHint: "We will send your funds back here if something goes wrong.",
    confirmNetwork: (network: string): string => `My wallet is on the ${network} test network`,
    missingAddress: { payout: "Enter the payout address.", refund: "Enter the refund address." },
    invalidAddress: (chain: string): string => `Incomplete or invalid ${chain} address.`,
    confirmationMissing: "Confirm your wallet network.",
    create: "Create swap",
    botCheck: "We could not check that you are not a bot. Refresh the page.",
    providerDown: (chain: string): string => `The ${chain} network is temporarily down. Choose another pair.`,
  },
  swapPage: {
    to: "to",
    expiresIn: (time: string): string => `Expires in ${time}`,
    steps: ["Deposit", "Confirmations", "Payout", "Done"],
    realCoins: (asset: string): string => `Do not send real ${asset}, you will not get it back.`,
    send: { before: "Send", after: "to the address below" },
    tolerance: (percent: string): string => `In one transaction, within ${percent}%.`,
    amount: "Amount",
    address: (network: string): string => `Address, ${network}`,
    missing: { title: "There is no such swap", advice: "Check the link.", newSwap: "New swap" },
  },
  eventLog: {
    title: "Events",
    live: "live",
    swapCreated: "Swap created",
    waitingForDeposit: (asset: string): string => `Waiting for the ${asset} deposit`,
  },
};

export type Dictionary = typeof en;
