import type { Dictionary } from "./en";

export const pl: Dictionary = {
  languageSwitch: "Język",
  testNetwork: { lead: "Sieć ", word: "testowa", rest: ": monety nie mają wartości" },
  serverStarting: "Serwer się uruchamia, to potrwa do minuty.",
  navigation: { menu: "Menu", swap: "Swap", howItWorks: "Jak to działa", about: "O projekcie" },
  swapForm: {
    title: "Nowy swap",
    youSend: "Wysyłasz",
    youGet: "Dostajesz",
    assetSent: "Wysyłana moneta",
    assetReceived: "Otrzymywana moneta",
    rate: "Kurs",
    floating: (fee) => `Zmienny, opłata ${fee}%`,
    fixed: (fee) => `Stały, opłata ${fee}%`,
    limits: (limits, asset) => `Od ${limits.minimum} do ${limits.maximum} ${asset} (${limits.minimumUsd}-${limits.maximumUsd} USD)`,
  },
  swapOrder: {
    payoutAddress: (network) => `Adres wypłaty, ${network}`,
    refundAddress: (network) => `Adres zwrotu, ${network}`,
    refundHint: "Tu odeślemy środki, jeśli coś pójdzie nie tak.",
    confirmNetwork: (network) => `Mój portfel jest w testowej sieci ${network}`,
    howToSet: "Jak ustawić?",
    missingAddress: { payout: "Podaj adres wypłaty.", refund: "Podaj adres zwrotu." },
    invalidAddress: (chain) => `Niepełny lub błędny adres ${chain}.`,
    confirmationMissing: "Potwierdź sieć portfela.",
    create: "Utwórz swap",
    botCheck: "Nie udało się sprawdzić, czy nie jesteś botem. Odśwież stronę.",
    providerDown: (chain) => `Sieć ${chain} chwilowo nie działa. Wybierz inną parę.`,
  },
  swapPage: {
    to: "na",
    expiresIn: (time) => `Wygasa za ${time}`,
    steps: ["Wpłata", "Potwierdzenia", "Wypłata", "Gotowe"],
    realCoins: (asset) => `Nie wysyłaj prawdziwych ${asset}, nie odzyskasz ich.`,
    send: { before: "Wpłać", after: "na adres poniżej" },
    tolerance: (percent) => `W jednej transakcji, z dokładnością do ${percent}%.`,
    amount: "Kwota",
    address: (network) => `Adres, ${network}`,
    missing: { title: "Nie ma takiego swapu", advice: "Sprawdź link.", newSwap: "Nowy swap" },
  },
  eventLog: {
    title: "Zdarzenia",
    live: "na żywo",
    swapCreated: "Swap utworzony",
    waitingForDeposit: (asset) => `Czekamy na wpłatę ${asset}`,
  },
  howItWorks: {
    title: "Jak to działa",
    steps: [
      "Wybierasz monety i podajesz dwa adresy: do wypłaty i do ewentualnego zwrotu.",
      "Wysyłasz testowe monety na adres swapu.",
      "Sieć potwierdza wpłatę. Trwa to od kilkudziesięciu sekund do kilku minut.",
      "Wymienione monety trafiają na Twój adres wypłaty.",
    ],
    refunds: {
      title: "Gdy coś pójdzie nie tak",
      text: "Zła kwota albo wpłata po terminie wraca na adres zwrotu, minus opłata sieciowa.",
    },
    setup: {
      title: "Ustaw portfel na sieć testową",
      wallets: [
        {
          coins: "ETH i SOL",
          name: "portfel Phantom",
          steps: [
            "Wybierz swój awatar w lewym górnym rogu, otwórz Settings, potem Developer Settings.",
            "Włącz Testnet Mode.",
            "Dla Solany wybierz Solana Devnet, dla Ethereum Sepolia.",
            "Skopiuj swój adres.",
          ],
        },
        {
          coins: "ETH",
          name: "portfel MetaMask",
          steps: [
            "W rozszerzeniu przeglądarki otwórz menu w prawym górnym rogu i wybierz Networks.",
            "Na dole listy włącz Show test networks.",
            "Wybierz Sepolia.",
            "Skopiuj swój adres.",
          ],
        },
      ],
      coins: {
        lead: "Darmowe monety testowe: ",
        sepolia: "krany Sepolia ETH na ethereum.org",
        between: ", devnet SOL z ",
        solana: "Solana Faucet",
      },
      warning: "Nigdy nie poprosimy o klucz ani słowa odzyskiwania portfela.",
    },
  },
  about: {
    title: "O projekcie",
    description:
      "Cambista Swap to demo wymiany krypto. Transakcje są prawdziwe i widać je w eksploratorach, ale sieci są testowe, a monety nie są nic warte.",
    code: "Kod na GitHubie",
  },
};
