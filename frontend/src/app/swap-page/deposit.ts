import { Component, computed, inject, input } from "@angular/core";
import { offer } from "../api/schema";
import type { Swap } from "../swaps";
import { Texts } from "../texts/texts";
import { CopyField } from "./copy-field";
import { ExplorerLink } from "./explorer-link";
import { PaymentCode } from "./payment-code";
import { paymentLink } from "./payment-link";

@Component({
  selector: "app-deposit",
  imports: [CopyField, ExplorerLink, PaymentCode],
  templateUrl: "./deposit.html",
  styleUrl: "./deposit.css",
})
export class Deposit {
  readonly swap = input.required<Swap>();

  protected readonly texts = inject(Texts);
  protected readonly network = computed(() => offer.networks[this.swap().deposit_asset].name);
  protected readonly link = computed(() => {
    const { deposit_asset: asset, deposit_address: address, deposit_amount: amount } = this.swap();

    return paymentLink(asset, address, amount);
  });
}
