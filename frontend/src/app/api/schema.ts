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
}
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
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
        ErrorCode: "VALIDATION";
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
        };
        /**
         * RateType
         * @enum {string}
         */
        RateType: "floating" | "fixed";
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
    get_quote_quote_get: {
        parameters: {
            query: {
                deposit_asset: "ETH" | "SOL";
                payout_asset: "ETH" | "SOL";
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
}

export const offer = {
  "assets": [
    "ETH",
    "SOL"
  ],
  "feePercent": {
    "floating": "3",
    "fixed": "4"
  },
  "amountDigits": {
    "whole": 20,
    "fraction": 18
  }
} as const;
