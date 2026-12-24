import { Component, computed, input } from "@angular/core";
import { offer } from "../api/schema";
import type { Swap } from "../swaps";

@Component({
  selector: "app-explorer-link",
  template: `<a [href]="address()" target="_blank" rel="noopener"><ng-content /></a>`,
  styles: `
    :host {
      display: block;
      margin-top: 1rem;
    }

    a {
      color: inherit;
      font-weight: 600;
      text-underline-offset: 0.25rem;
    }

    a:focus-visible {
      outline: 2px solid var(--brand);
      outline-offset: 2px;
    }
  `,
})
export class ExplorerLink {
  readonly asset = input.required<Swap["deposit_asset"]>();
  readonly page = input<"tx" | "address">("tx");
  readonly of = input.required<string>();

  protected readonly address = computed(() =>
    offer.networks[this.asset()].explorer.replace("{path}", `${this.page()}/${encodeURIComponent(this.of())}`),
  );
}
