import { Component, computed, inject, input, signal } from "@angular/core";
import { correction, generate } from "lean-qr";
import { toSvgPath } from "lean-qr/extras/svg";
import { Texts } from "../texts/texts";

const QUIET_ZONE_MODULES = 4;

@Component({
  selector: "app-payment-code",
  templateUrl: "./payment-code.html",
  styleUrls: ["../outline-button.css", "./payment-code.css"],
})
export class PaymentCode {
  readonly content = input.required<string>();
  readonly name = input.required<string>();

  private readonly code = computed(() => generate(this.content(), { minCorrectionLevel: correction.M }));

  protected readonly texts = inject(Texts);
  protected readonly isOpen = signal(false);
  protected readonly edge = -QUIET_ZONE_MODULES;
  protected readonly side = computed(() => this.code().size + 2 * QUIET_ZONE_MODULES);
  protected readonly path = computed(() => toSvgPath(this.code()));

  protected toggle(): void {
    this.isOpen.update((isOpen) => !isOpen);
  }
}
