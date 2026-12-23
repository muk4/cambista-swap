import { Component, inject } from "@angular/core";
import { RouterLink } from "@angular/router";
import { type Language, Texts } from "../texts/texts";

@Component({
  selector: "app-header",
  imports: [RouterLink],
  template: `
    <header>
      <a class="brand" href="/" routerLink="/">
        <span class="logo" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M4 8h16m-4-4 4 4-4 4M20 16H4m4-4-4 4 4 4" />
          </svg>
        </span>
        Cambista Swap
      </a>
      <div class="languages" role="group" [attr.aria-label]="texts.current().languageSwitch">
        @for (option of languages; track option.code) {
          <button type="button" [attr.aria-pressed]="texts.language() === option.code" (click)="texts.use(option.code)">{{ option.label }}</button>
        }
      </div>
    </header>
  `,
  styleUrl: "./header.css",
})
export class Header {
  protected readonly texts = inject(Texts);
  protected readonly languages: { code: Language; label: string }[] = [
    { code: "pl", label: "PL" },
    { code: "en", label: "EN" },
  ];
}
