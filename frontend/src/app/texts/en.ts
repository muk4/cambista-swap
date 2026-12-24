import type { Limits } from "../swap-form/limits";

export const en = {
  languageSwitch: "Language",
  testNetwork: { lead: "", word: "Test", rest: " network: coins have no value" },
  serverStarting: "The server is starting, this can take up to a minute.",
  navigation: { menu: "Menu", swap: "Swap", howItWorks: "How it works", about: "About" },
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
    howToSet: "How to set it up?",
    missingAddress: { payout: "Enter the payout address.", refund: "Enter the refund address." },
    invalidAddress: (chain: string): string => `Incomplete or invalid ${chain} address.`,
    confirmationMissing: "Confirm your wallet network.",
    create: "Create swap",
    botCheck: "We could not check that you are not a bot. Refresh the page.",
    providerDown: (chain: string): string => `The ${chain} network is temporarily down. Choose another pair.`,
    swapLimit: "Too many swaps at once. Try again in a moment.",
    notEnoughFunds: (asset: string, most: string): string => `We do not have enough ${asset}. You can swap at most ${most} right now.`,
    outOfFunds: (asset: string): string => `We are out of ${asset} for now. Choose another pair.`,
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
    usualTime: (asset: string): string => (asset === "SOL" ? "Usually under a minute." : "Usually 1-2 minutes."),
    confirming: (progress: string): string => `Wait for deposit confirmations (${progress})`,
    payingOut: (progress: string): string => `Wait for payout confirmations (${progress})`,
    payingTo: (address: string): string => `To address ${address}.`,
    completed: "Done, check your wallet",
    paidOut: (amount: string, address: string): string => `${amount} is at address ${address}.`,
    missing: { title: "There is no such swap", advice: "Check the link.", newSwap: "New swap" },
  },
  eventLog: {
    title: "Events",
    live: "live",
    swapCreated: "Swap created",
    waitingForDeposit: (asset: string): string => `Waiting for the ${asset} deposit`,
    depositDetected: (amount: string): string => `Deposit of ${amount} detected`,
    confirmations: {
      deposit: (progress: string): string => `Deposit confirmations ${progress}`,
      payout: (progress: string): string => `Payout confirmations ${progress}`,
    },
    depositConfirmed: (progress: string): string => `Deposit confirmed (${progress})`,
    rateSet: (amount: string): string => `Rate set, payout ${amount}`,
    payoutSent: "Payout sent",
    payoutConfirmed: (progress: string): string => `Payout confirmed (${progress})`,
    swapCompleted: "Swap completed",
  },
  howItWorks: {
    title: "How it works",
    steps: [
      "You pick the coins and enter two addresses: one for the payout and one for a possible refund.",
      "You send test coins to the address of the swap.",
      "The network confirms the deposit. It takes from under a minute to a few minutes.",
      "The exchanged coins arrive at your payout address.",
    ],
    refunds: {
      title: "When something goes wrong",
      text: "A wrong amount or a deposit after the deadline goes back to the refund address, minus the network fee.",
    },
    setup: {
      title: "Set your wallet to a test network",
      wallets: [
        {
          coins: "ETH and SOL",
          name: "Phantom wallet",
          steps: [
            "Select your profile avatar in the upper left, open Settings, then Developer Settings.",
            "Turn on Testnet Mode.",
            "For Solana choose Solana Devnet, for Ethereum choose Sepolia.",
            "Copy your address.",
          ],
        },
        {
          coins: "ETH",
          name: "MetaMask wallet",
          steps: [
            "In the browser extension, open the menu in the top right corner and select Networks.",
            "At the bottom of the list, turn on Show test networks.",
            "Select Sepolia.",
            "Copy your address.",
          ],
        },
      ],
      coins: {
        lead: "Free test coins: ",
        sepolia: "Sepolia ETH faucets on ethereum.org",
        between: ", devnet SOL from the ",
        solana: "Solana Faucet",
      },
      warning: "We will never ask for your wallet key or recovery words.",
    },
  },
  about: {
    title: "About",
    description:
      "Cambista Swap is a demo of crypto swaps. The transactions are real and you can see them in explorers, but the networks are test networks and the coins are worth nothing.",
    code: "Code on GitHub",
  },
};

export type Dictionary = typeof en;
