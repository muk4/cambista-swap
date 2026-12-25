import { Component, inject, signal } from "@angular/core";
import { RouterLink } from "@angular/router";
import { LastSwap } from "../last-swap";
import { PageLink } from "../page-link";
import { Texts } from "../texts/texts";

@Component({
  selector: "app-return-link",
  imports: [PageLink, RouterLink],
  template: `
    @if (id(); as id) {
      <a class="text-link" appPageLink href="/swap/{{ id }}" [routerLink]="['/swap', id]">{{ texts.current().swapForm.returnToLast }}</a>
    }
  `,
  styles: `
    a {
      display: inline-block;
      margin-bottom: 2.5rem;
    }

    @media (max-width: 30rem) {
      a {
        margin-top: 0.5rem;
      }
    }
  `,
  host: { "(window:storage)": "read()" },
})
export class ReturnLink {
  private readonly lastSwap = inject(LastSwap);

  protected readonly texts = inject(Texts);
  protected readonly id = signal(this.lastSwap.read());

  protected read(): void {
    this.id.set(this.lastSwap.read());
  }
}
