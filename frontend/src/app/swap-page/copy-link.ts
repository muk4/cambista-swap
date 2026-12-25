import { DOCUMENT } from "@angular/common";
import { Component, computed, inject, input } from "@angular/core";
import { swapLink } from "../swap-link";
import { Texts } from "../texts/texts";
import { CopyField } from "./copy-field";

@Component({
  selector: "app-copy-link",
  imports: [CopyField],
  template: `
    @let page = texts.current().swapPage;
    <app-copy-field
      class="save reserved"
      [value]="link()"
      [button]="page.copyLink"
      [copied]="page.linkCopied"
      [refused]="page.copyRefused"
      [fieldName]="page.swapLink"
    >
      <p>{{ page.saveLink }}</p>
    </app-copy-field>
  `,
  styles: `
    :host {
      display: block;
    }

    p {
      margin: 0;
      color: var(--body-ink);
      font-size: 0.9375rem;
    }
  `,
})
export class CopyLink {
  readonly id = input.required<string>();

  private readonly document = inject(DOCUMENT);

  protected readonly texts = inject(Texts);
  protected readonly link = computed(() => swapLink(this.id(), this.document.baseURI));
}
