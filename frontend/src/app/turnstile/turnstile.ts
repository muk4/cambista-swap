import { Component, ElementRef, inject } from "@angular/core";
import { takeUntilDestroyed, toObservable } from "@angular/core/rxjs-interop";
import { BehaviorSubject, catchError, defer, EMPTY, filter, Observable, of, switchMap, take } from "rxjs";
import { config } from "../config";
import { type Language, Texts } from "../texts/texts";
import { IS_BOT_CHECK_ON, TURNSTILE, type TurnstileApi } from "./turnstile-api";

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

    :host([hidden]) {
      display: none;
    }
  `,
  host: { "[hidden]": "!isOn" },
})
export class Turnstile {
  protected readonly isOn = inject(IS_BOT_CHECK_ON);
  private readonly load = inject(TURNSTILE);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly issued = new BehaviorSubject<string | null>("");
  private widget: Widget | null = null;

  constructor() {
    if (this.isOn) {
      toObservable(inject(Texts).language)
        .pipe(
          switchMap((language) => this.shown(language)),
          takeUntilDestroyed(),
        )
        .subscribe();
    }
  }

  nextToken(): Observable<string | null> {
    if (!this.isOn) {
      return of("");
    }

    return this.issued.pipe(
      filter((token) => token !== ""),
      take(1),
    );
  }

  reset(): void {
    if (this.widget) {
      this.issued.next("");
      this.widget.api.reset(this.widget.id);
    }
  }

  private shown(language: Language): Observable<never> {
    return defer(() => {
      this.issued.next("");

      return this.load();
    }).pipe(
      switchMap((api) => this.rendered(api, language)),
      catchError(() => {
        this.issued.next(null);

        return EMPTY;
      }),
    );
  }

  private rendered(api: TurnstileApi, language: Language): Observable<never> {
    return new Observable<never>(() => {
      const forget = () => this.issued.next("");
      const id = api.render(this.host.nativeElement, {
        sitekey: config.turnstileSiteKey,
        language,
        appearance: "interaction-only",
        size: "flexible",
        callback: (token) => this.issued.next(token),
        "expired-callback": forget,
        "error-callback": () => this.issued.next(null),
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
