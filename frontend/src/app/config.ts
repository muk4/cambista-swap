declare const BACKEND_URL: string;

export const config = {
  backendUrl: BACKEND_URL,
  serverStartingNoticeAfterMs: 1500,
  serverRetryDelayMs: 3000,
  serverRequestTimeoutMs: 30_000,
  quoteRefreshMs: 60_000,
  payoutShownDigits: 6,
};
