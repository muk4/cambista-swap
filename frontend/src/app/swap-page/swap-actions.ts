import { Component, computed, inject, input } from "@angular/core";
import { RouterLink } from "@angular/router";
import { PageLink } from "../page-link";
import type { Swap } from "../swaps";
import { Texts } from "../texts/texts";
import { CopyLink } from "./copy-link";

const settledStatuses: Swap["status"][] = ["completed", "expired", "refunded"];

@Component({
  selector: "app-swap-actions",
  imports: [CopyLink, PageLink, RouterLink],
  template: `
    @if (isSettled()) {
      <a class="primary" appPageLink href="/" routerLink="/">{{ texts.current().swapPage.missing.newSwap }}</a>
    } @else {
      <app-copy-link [id]="swap().id" />
    }
  `,
  styles: `
    :host {
      display: block;
      margin-top: 2rem;
    }
  `,
})
export class SwapActions {
  readonly swap = input.required<Swap>();

  protected readonly texts = inject(Texts);
  protected readonly isSettled = computed(() => settledStatuses.includes(this.swap().status));
}
