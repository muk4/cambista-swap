import { DOCUMENT } from "@angular/common";
import { afterNextRender, Component, computed, DestroyRef, type ElementRef, effect, Injector, inject, input, signal, viewChild } from "@angular/core";
import { config } from "../config";
import { swapLink } from "../swap-link";
import { Texts } from "../texts/texts";

@Component({
  selector: "app-copy-link",
  templateUrl: "./copy-link.html",
  styleUrls: ["../address-field.css", "./copy-link.css"],
})
export class CopyLink {
  readonly id = input.required<string>();

  private readonly destroyRef = inject(DestroyRef);
  private readonly document = inject(DOCUMENT);
  private readonly injector = inject(Injector);
  private readonly field = viewChild<ElementRef<HTMLTextAreaElement>>("field");

  protected readonly texts = inject(Texts);
  protected readonly link = computed(() => swapLink(this.id(), this.document.baseURI));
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
      await navigator.clipboard.writeText(this.link());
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
