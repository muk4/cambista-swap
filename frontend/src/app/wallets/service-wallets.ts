import { HttpClient } from "@angular/common/http";
import { Component, inject } from "@angular/core";
import { toSignal } from "@angular/core/rxjs-interop";
import { catchError, of, timeout } from "rxjs";
import { shortenAddress } from "../address";
import { shortenAmount } from "../amount";
import type { components } from "../api/schema";
import { config } from "../config";
import { CopyField } from "../swap-page/copy-field";
import { ExplorerLink } from "../swap-page/explorer-link";
import { Texts } from "../texts/texts";

type Shown = components["schemas"]["WalletBody"][] | "checking" | "failed";

@Component({
  selector: "app-service-wallets",
  imports: [CopyField, ExplorerLink],
  templateUrl: "./service-wallets.html",
  styleUrl: "./service-wallets.css",
})
export class ServiceWallets {
  protected readonly texts = inject(Texts);
  protected readonly wallets = toSignal(
    inject(HttpClient)
      .get<Shown>(`${config.backendUrl}/wallets`)
      .pipe(
        timeout(config.balancesTimeoutMs),
        catchError(() => of<Shown>("failed")),
      ),
    { initialValue: "checking" },
  );

  protected amount(amount: string): string {
    return shortenAmount(amount, config.payoutShownDigits);
  }

  protected readonly shortenAddress = shortenAddress;
}
