import { computed, Directive, input } from "@angular/core";
import { offer } from "./api/schema";
import { config } from "./config";
import type { AssetCode } from "./swap-form/quotes";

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

  protected readonly maxLength = config.addressMaxLength;
  protected readonly placeholder = computed(() => (offer.networks[this.asset()].chain === "Ethereum" ? "0x..." : ""));
}
