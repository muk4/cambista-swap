import { afterNextRender, Component, DestroyRef, type ElementRef, effect, Injector, inject, input, signal, viewChild } from "@angular/core";
import { config } from "../config";
import { Texts } from "../texts/texts";

@Component({
  selector: "app-copy-field",
  templateUrl: "./copy-field.html",
  styleUrls: ["../address-field.css", "../outline-button.css", "./copy-field.css"],
})
export class CopyField {
  readonly value = input.required<string>();
  readonly button = input.required<string>();
  readonly buttonName = input<string>();
  readonly copied = input.required<string>();
  readonly refused = input.required<string>();
  readonly fieldName = input.required<string>();

  private readonly destroyRef = inject(DestroyRef);
  private readonly injector = inject(Injector);
  private readonly field = viewChild<ElementRef<HTMLTextAreaElement>>("field");

  protected readonly texts = inject(Texts);
  protected readonly outcome = signal<"copied" | "refused" | null>(null);

  constructor() {
    effect((onCleanup) => {
      if (this.outcome() === "copied") {
        const hiding = setTimeout(() => this.outcome.set(null), config.copiedNoticeMs);

        onCleanup(() => clearTimeout(hiding));
      }
    });
  }

  protected async copy(): Promise<void> {
    this.outcome.set(null);

    try {
      await navigator.clipboard.writeText(this.value());
      this.outcome.set("copied");
    } catch {
      this.outcome.set("refused");

      if (!this.destroyRef.destroyed) {
        afterNextRender(() => this.offerByHand(), { injector: this.injector });
      }
    }
  }

  private offerByHand(): void {
    const field = this.field()?.nativeElement;

    field?.focus();
    field?.select();
  }
}
