import { offer } from "./api/schema";

declare const BACKEND_URL: string;
declare const TURNSTILE_SITE_KEY: string;

export const config = {
  backendUrl: BACKEND_URL,
  serverStartingNoticeAfterMs: 1500,
  serverRetryDelayMs: 3000,
  rateLimitedRetryDelayMs: 15_000,
  serverRequestTimeoutMs: 30_000,
  quoteRefreshMs: 60_000,
  balancesTimeoutMs: 90_000,
  payoutShownDigits: 6,
  swapRefreshMs: 5000,
  expiryWarningSeconds: 600,
  copiedNoticeMs: 4000,
  addressMaxLength: 128,
  isBotCheckOn: offer.isBotCheckOn,
  isBitcoinOn: offer.isBitcoinOn,
  turnstileTimeoutMs: 30_000,
  turnstileSiteKey: TURNSTILE_SITE_KEY,
  turnstileScriptUrl: "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit",
  repositoryUrl: "https://github.com/muk4/cambista-swap",
  sepoliaFaucetsUrl: "https://ethereum.org/developers/docs/networks/#sepolia",
  solanaFaucetUrl: "https://faucet.solana.com/",
  signetFaucetsUrl: "https://en.bitcoin.it/wiki/Signet#Faucets",
};
