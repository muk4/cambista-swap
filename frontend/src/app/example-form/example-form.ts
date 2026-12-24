import { Component, computed, inject, signal, viewChild } from "@angular/core";
import { toObservable, toSignal } from "@angular/core/rxjs-interop";
import { RouterLink } from "@angular/router";
import { InputText } from "primeng/inputtext";
import { switchMap } from "rxjs";
import { offer } from "../api/schema";
import { PageLink } from "../page-link";
import { ServerNotice } from "../server-notice/server-notice";
import { type AssetCode, Quotes, quotedPayout, type RateType } from "../swap-form/quotes";
import { RatePicker } from "../swap-form/rate-picker";
import { knownRefusal } from "../swap-form/refusal";
import { ReturnLink } from "../swap-form/return-link";
import { type CreateSwap, SendSwap } from "../swap-form/send-swap";
import { type NewExample, Swaps } from "../swaps";
import { Texts } from "../texts/texts";

@Component({
  selector: "app-example-form",
  imports: [InputText, PageLink, RatePicker, ReturnLink, RouterLink, SendSwap, ServerNotice],
  templateUrl: "./example-form.html",
  styleUrls: [
    "../swap-form/fields.css",
    "../swap-form/field-box.css",
    "../swap-form/swap-form.css",
    "../address-field.css",
    "../send-form.css",
    "../example-note.css",
    "./example-form.css",
  ],
})
export class ExampleForm {
  private readonly quotes = inject(Quotes);
  private readonly swaps = inject(Swaps);
  private readonly sender = viewChild.required(SendSwap);

  protected readonly texts = inject(Texts);
  protected readonly networks = offer.networks;
  protected readonly rateType = signal<RateType>("floating");
  protected readonly offered = toSignal(toObservable(this.rateType).pipe(switchMap((rateType) => this.quotes.watchExample(rateType))));

  protected readonly deposit = computed<AssetCode>(() => this.offered()?.deposit_asset ?? offer.assets[0]);
  protected readonly payout = computed<AssetCode>(() => this.offered()?.payout_asset ?? offer.assets[1]);
  protected readonly payoutText = computed(() => {
    const offered = this.offered();

    return offered ? quotedPayout(offered.payout_amount, this.rateType()) : "";
  });
  protected readonly create = computed<CreateSwap>(() => {
    const rateType = this.rateType();

    return (check) => this.swaps.createExample({ ...(Object.fromEntries([["rate_type", rateType]]) as Pick<NewExample, "rate_type">), ...check });
  });
  protected readonly known = computed(() => {
    const offered = this.offered();

    return knownRefusal(offered?.down_network, offered?.shortage ? { asset: this.payout(), maximum: null } : null);
  });

  protected submit(event: Event): void {
    event.preventDefault();

    if (this.sender().isSending()) {
      return;
    }

    this.sender().forgetRefusal();
    this.sender().send();
  }
}
