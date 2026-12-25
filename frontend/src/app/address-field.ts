import { computed, Directive, inject, input } from "@angular/core";
import { config } from "./config";
import type { AssetCode } from "./swap-form/quotes";
import { byAsset } from "./texts/by-asset";
import { Texts } from "./texts/texts";

@Directive({
  selector: "textarea[appAddressField]",
  host: {
    rows: "1",
    autocomplete: "off",
    autocapitalize: "off",
    spellcheck: "false",
    "[maxLength]": "maxLength",
    "[placeholder]": "placeholder()",
  },
})
export class AddressField {
  readonly asset = input.required<AssetCode>({ alias: "appAddressField" });

  private readonly texts = inject(Texts);

  protected readonly maxLength = config.addressMaxLength;
  protected readonly placeholder = computed(() =>
    byAsset(this.asset(), { bitcoin: "tb1...", ethereum: "0x...", solana: this.texts.current().solanaAddress }),
  );
}
