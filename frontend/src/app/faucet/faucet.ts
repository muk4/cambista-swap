import { afterNextRender, Component, type ElementRef, Injector, inject, input, signal, viewChild } from "@angular/core";
import type { AssetCode } from "../swap-form/quotes";
import { Texts } from "../texts/texts";
import { FaucetClaim } from "./faucet-claim";

@Component({
  selector: "app-faucet",
  imports: [FaucetClaim],
  templateUrl: "./faucet.html",
  styleUrl: "./faucet.css",
})
export class Faucet {
  private readonly injector = inject(Injector);
  private readonly dialog = viewChild<ElementRef<HTMLDialogElement>>("dialog");
  private readonly claim = viewChild(FaucetClaim);

  readonly asset = input.required<AssetCode>();

  protected readonly texts = inject(Texts);
  protected readonly isKept = signal(false);

  protected open(): void {
    this.isKept.set(true);
    afterNextRender(() => this.show(), { injector: this.injector });
  }

  protected closed(): void {
    this.isKept.set(this.claim()?.isSending() ?? false);
  }

  private show(): void {
    const dialog = this.dialog()?.nativeElement;

    dialog?.showModal();
    dialog?.querySelector<HTMLElement>("h3, select")?.focus();
  }
}
