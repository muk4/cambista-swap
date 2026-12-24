import { HttpClient } from "@angular/common/http";
import { Injectable, inject } from "@angular/core";
import { map, type Observable, retry, timeout, timer } from "rxjs";
import type { components } from "../api/schema";
import { config } from "../config";
import { retryDelayAfter } from "../too-many-requests";

export type NewClaim = components["schemas"]["NewClaimBody"];
export type Grant = components["schemas"]["GrantBody"];
export type Amounts = components["schemas"]["FaucetBody"]["amounts"];

@Injectable({ providedIn: "root" })
export class Faucets {
  private readonly http = inject(HttpClient);
  private readonly url = `${config.backendUrl}/faucet`;

  amounts(): Observable<Amounts> {
    return this.http.get<components["schemas"]["FaucetBody"]>(this.url).pipe(
      timeout(config.serverRequestTimeoutMs),
      map((body) => body.amounts),
      retry({ delay: (error: unknown) => timer(retryDelayAfter(error)) }),
    );
  }

  claim(claim: NewClaim): Observable<Grant> {
    return this.http.post<Grant>(this.url, claim).pipe(timeout(config.serverRequestTimeoutMs));
  }
}
