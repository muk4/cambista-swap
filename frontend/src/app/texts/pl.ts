import type { Dictionary } from "./en";

export const pl: Dictionary = {
  languageSwitch: "Język",
  testNetwork: { lead: "Sieć ", word: "testowa", rest: ": monety nie mają wartości" },
  serverStarting: "Serwer się uruchamia, to potrwa do minuty.",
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
};
