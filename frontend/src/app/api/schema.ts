export interface paths {
    "/health": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Health */
        get: operations["get_health_health_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/wallets": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Wallets */
        get: operations["get_wallets_wallets_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/quote": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Quote */
        get: operations["get_quote_quote_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/swaps": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Post Swap */
        post: operations["post_swap_swaps_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/swaps/example": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Example */
        get: operations["get_example_swaps_example_get"];
        put?: never;
        /** Post Example */
        post: operations["post_example_swaps_example_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/swaps/{guid}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Swap */
        get: operations["get_swap_swaps__guid__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/swaps/{guid}/events": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Events */
        get: operations["get_events_swaps__guid__events_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/faucet": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Faucet */
        get: operations["get_faucet_faucet_get"];
        put?: never;
        /** Post Faucet */
        post: operations["post_faucet_faucet_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
}
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
        /** ConfirmationsBody */
        ConfirmationsBody: {
            /** Count */
            count: number;
            /** Required */
            required: number;
        };
        /** ErrorBody */
        ErrorBody: {
            code: components["schemas"]["ErrorCode"];
            /** Fields */
            fields: string[];
            /** Params */
            params: {
                [key: string]: string;
            };
        };
        /**
         * ErrorCode
         * @enum {string}
         */
        ErrorCode: "VALIDATION" | "BOT_CHECK" | "PROVIDER_DOWN" | "NO_LIQUIDITY" | "SWAP_LIMIT" | "NOT_FOUND" | "RATE_LIMITED" | "FAUCET_LIMIT" | "FAUCET_EMPTY" | "EXAMPLE_LIMIT";
        /** EventBody */
        EventBody: {
            /** Id */
            id: number;
            type: components["schemas"]["EventType"];
            /** Data */
            data: {
                [key: string]: string;
            };
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /**
         * EventType
         * @enum {string}
         */
        EventType: "swap_created" | "waiting_for_deposit" | "deposit_detected" | "confirmations" | "deposit_confirmed" | "rate_set" | "payout_sent" | "payout_retrying" | "payout_confirmed" | "swap_completed" | "amount_outside_tolerance" | "late_deposit" | "refund_sent" | "refund_confirmed" | "swap_expired" | "error";
        /** ExampleBody */
        ExampleBody: {
            /**
             * Deposit Asset
             * @enum {string}
             */
            deposit_asset: "ETH" | "SOL" | "BTC";
            /**
             * Payout Asset
             * @enum {string}
             */
            payout_asset: "ETH" | "SOL" | "BTC";
            /** Deposit Amount */
            deposit_amount: string;
            /** Payout Amount */
            payout_amount: string;
            /** Usd */
            usd: string;
            /** Payout Address */
            payout_address: string;
            /** Refund Address */
            refund_address: string;
            /** Shortage */
            shortage: boolean;
            /** Down Network */
            down_network: string | null;
        };
        /** FaucetBody */
        FaucetBody: {
            /** Amounts */
            amounts: {
                [key: string]: string;
            };
        };
        /** GrantBody */
        GrantBody: {
            /**
             * Asset
             * @enum {string}
             */
            asset: "ETH" | "SOL" | "BTC";
            /** Amount */
            amount: string;
            /** Tx Hash */
            tx_hash: string | null;
        };
        /** HTTPValidationError */
        HTTPValidationError: {
            /** Detail */
            detail?: components["schemas"]["ValidationError"][];
        };
        /** NewClaimBody */
        NewClaimBody: {
            /**
             * Asset
             * @enum {string}
             */
            asset: "ETH" | "SOL" | "BTC";
            /** Address */
            address: string;
            /**
             * Turnstile Token
             * @default
             */
            turnstile_token: string;
        };
        /** NewExampleBody */
        NewExampleBody: {
            rate_type: components["schemas"]["RateType"];
            /**
             * Turnstile Token
             * @default
             */
            turnstile_token: string;
        };
        /** NewSwapBody */
        NewSwapBody: {
            /**
             * Deposit Asset
             * @enum {string}
             */
            deposit_asset: "ETH" | "SOL" | "BTC";
            /**
             * Payout Asset
             * @enum {string}
             */
            payout_asset: "ETH" | "SOL" | "BTC";
            rate_type: components["schemas"]["RateType"];
            /** Amount */
            amount: string;
            /** Payout Address */
            payout_address: string;
            /** Refund Address */
            refund_address: string;
            /**
             * Turnstile Token
             * @default
             */
            turnstile_token: string;
        };
        /** QuoteBody */
        QuoteBody: {
            /** Deposit Amount */
            deposit_amount: string;
            /** Payout Amount */
            payout_amount: string;
            /** Rate */
            rate: string;
            /** Fee */
            fee: string;
            /** Minimum */
            minimum: string;
            /** Maximum */
            maximum: string;
            /** Minimum Usd */
            minimum_usd: string;
            /** Maximum Usd */
            maximum_usd: string;
            shortage: components["schemas"]["ShortageBody"] | null;
            /** Down Network */
            down_network: string | null;
        };
        /**
         * RateType
         * @enum {string}
         */
        RateType: "floating" | "fixed";
        /** RefundBody */
        RefundBody: {
            /** Received Amount */
            received_amount: string;
            /** Sent Amount */
            sent_amount: string | null;
        };
        /** ShortageBody */
        ShortageBody: {
            /** Asset */
            asset: string;
            /** Maximum */
            maximum: string | null;
        };
        /** SwapBody */
        SwapBody: {
            /** Id */
            id: string;
            status: components["schemas"]["SwapStatus"];
            reason: components["schemas"]["SwapReason"] | null;
            /**
             * Deposit Asset
             * @enum {string}
             */
            deposit_asset: "ETH" | "SOL" | "BTC";
            /**
             * Payout Asset
             * @enum {string}
             */
            payout_asset: "ETH" | "SOL" | "BTC";
            rate_type: components["schemas"]["RateType"];
            /** Deposit Amount */
            deposit_amount: string;
            /** Payout Amount */
            payout_amount: string;
            /** Received Amount */
            received_amount: string | null;
            /** Deposit Address */
            deposit_address: string;
            /** Payout Address */
            payout_address: string;
            /** Seconds Left */
            seconds_left: number;
            /** Refund Until */
            refund_until: string | null;
            refund: components["schemas"]["RefundBody"] | null;
            confirmations: components["schemas"]["ConfirmationsBody"] | null;
            /** Leaves Further Deposits */
            leaves_further_deposits: boolean;
            /** Contact Email */
            contact_email: string | null;
            /** Payment Tx Hash */
            payment_tx_hash: string | null;
            /** Is Example */
            is_example: boolean;
        };
        /**
         * SwapReason
         * @enum {string}
         */
        SwapReason: "wrong_amount" | "late_deposit" | "below_fee" | "no_confirmations" | "payment_failed";
        /**
         * SwapStatus
         * @enum {string}
         */
        SwapStatus: "waiting_deposit" | "confirming" | "paying_out" | "completed" | "expired" | "refunding" | "refunded" | "failed";
        /** ValidationError */
        ValidationError: {
            /** Location */
            loc: (string | number)[];
            /** Message */
            msg: string;
            /** Error Type */
            type: string;
            /** Input */
            input?: unknown;
            /** Context */
            ctx?: Record<string, never>;
        };
        /** WalletBody */
        WalletBody: {
            /**
             * Asset
             * @enum {string}
             */
            asset: "ETH" | "SOL" | "BTC";
            /** Is Test */
            is_test: boolean;
            /** Address */
            address: string;
            /** Balance */
            balance: string;
            /** Value Usd */
            value_usd: string;
            /** Free */
            free: string | null;
            /** Is Low */
            is_low: boolean;
        };
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type $defs = Record<string, never>;
export interface operations {
    get_health_health_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "text/plain": string;
                };
            };
            /** @description Service Unavailable */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
        };
    };
    get_wallets_wallets_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WalletBody"][];
                };
            };
            /** @description Service Unavailable */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
        };
    };
    get_quote_quote_get: {
        parameters: {
            query: {
                deposit_asset: "ETH" | "SOL" | "BTC";
                payout_asset: "ETH" | "SOL" | "BTC";
                rate_type: components["schemas"]["RateType"];
                amount?: string | null;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["QuoteBody"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
        };
    };
    post_swap_swaps_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["NewSwapBody"];
            };
        };
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SwapBody"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
            /** @description Service Unavailable */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
        };
    };
    get_example_swaps_example_get: {
        parameters: {
            query: {
                rate_type: components["schemas"]["RateType"];
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ExampleBody"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    post_example_swaps_example_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["NewExampleBody"];
            };
        };
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SwapBody"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
            /** @description Too Many Requests */
            429: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
            /** @description Service Unavailable */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
        };
    };
    get_swap_swaps__guid__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                guid: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SwapBody"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_events_swaps__guid__events_get: {
        parameters: {
            query?: {
                after?: number;
            };
            header?: never;
            path: {
                guid: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["EventBody"][];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
        };
    };
    get_faucet_faucet_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FaucetBody"];
                };
            };
        };
    };
    post_faucet_faucet_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["NewClaimBody"];
            };
        };
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["GrantBody"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
            /** @description Too Many Requests */
            429: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
            /** @description Service Unavailable */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorBody"];
                };
            };
        };
    };
}

export const offer = {
  "assets": [
    "ETH",
    "SOL",
    "BTC"
  ],
  "feePercent": {
    "floating": "3",
    "fixed": "4"
  },
  "amountDigits": {
    "whole": 20,
    "fraction": 18
  },
  "networks": {
    "ETH": {
      "chain": "Ethereum",
      "name": "Ethereum Sepolia",
      "explorer": "https://sepolia.etherscan.io/{path}",
      "decimals": 18
    },
    "SOL": {
      "chain": "Solana",
      "name": "Solana devnet",
      "explorer": "https://explorer.solana.com/{path}?cluster=devnet",
      "decimals": 9
    },
    "BTC": {
      "chain": "Bitcoin",
      "name": "Bitcoin signet",
      "explorer": "https://mempool.space/signet/{path}",
      "decimals": 8
    }
  },
  "ethereumChainId": 11155111,
  "tolerancePercent": "2",
  "faucetAssets": [
    "ETH",
    "SOL",
    "BTC"
  ],
  "isBotCheckOn": false,
  "isBitcoinOn": false
} as const;
