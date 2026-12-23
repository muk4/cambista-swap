import { Component, ElementRef, inject, signal } from "@angular/core";
import { takeUntilDestroyed, toObservable } from "@angular/core/rxjs-interop";
import { catchError, defer, EMPTY, Observable, switchMap } from "rxjs";
import { config } from "../config";
import { type Language, Texts } from "../texts/texts";
import { TURNSTILE, type TurnstileApi } from "./turnstile-api";

interface Widget {
  api: TurnstileApi;
  id: string;
}

@Component({
  selector: "app-turnstile",
  template: "",
  styles: `
    :host {
      display: block;
    }
  `,
})
export class Turnstile {
  private readonly load = inject(TURNSTILE);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly issued = signal("");
  private widget: Widget | null = null;

  readonly token = this.issued.asReadonly();

  constructor() {
    toObservable(inject(Texts).language)
      .pipe(
        switchMap((language) => this.shown(language)),
        takeUntilDestroyed(),
      )
      .subscribe();
  }

  reset(): void {
    this.issued.set("");

    if (this.widget) {
      this.widget.api.reset(this.widget.id);
    }
  }

  private shown(language: Language): Observable<never> {
    return defer(() => this.load()).pipe(
      switchMap((api) => this.rendered(api, language)),
      catchError(() => EMPTY),
    );
  }

  private rendered(api: TurnstileApi, language: Language): Observable<never> {
    return new Observable<never>(() => {
      const forget = () => this.issued.set("");
      const id = api.render(this.host.nativeElement, {
        sitekey: config.turnstileSiteKey,
        language,
        appearance: "interaction-only",
        size: "flexible",
        callback: (token) => this.issued.set(token),
        "expired-callback": forget,
        "error-callback": forget,
      });

      this.widget = { api, id };

      return () => {
        this.widget = null;
        forget();
        api.remove(id);
      };
    });
  }
}
