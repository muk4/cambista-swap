import { HttpErrorResponse } from "@angular/common/http";
import {
  afterRenderEffect,
  Component,
  computed,
  DestroyRef,
  type ElementRef,
  inject,
  linkedSignal,
  model,
  output,
  signal,
  viewChild,
} from "@angular/core";
import { takeUntilDestroyed, toSignal } from "@angular/core/rxjs-interop";
import { concatMap, map, type Observable, of, throwError, timeout } from "rxjs";
import { takeAddress } from "../address";
import { type components, offer } from "../api/schema";
import { config } from "../config";
import { ServerNotice } from "../server-notice/server-notice";
import { ServerStatus } from "../server-status";
import type { AssetCode } from "../swap-form/quotes";
import { ExplorerLink } from "../swap-page/explorer-link";
import { Texts } from "../texts/texts";
import { Turnstile } from "../turnstile/turnstile";
import { Faucets, type Grant, type NewClaim } from "./faucets";

type ErrorBody = components["schemas"]["ErrorBody"];
type Refusal = ErrorBody["code"] | "NO_ANSWER" | "MISSING_ADDRESS";

type Sent = Grant & { address: string };

const noToken: Partial<ErrorBody> = { code: "BOT_CHECK" };
const addressRefusals: Refusal[] = ["VALIDATION", "MISSING_ADDRESS", "FAUCET_LIMIT"];

@Component({
  selector: "app-faucet-claim",
  imports: [ExplorerLink, ServerNotice, Turnstile],
  templateUrl: "./faucet-claim.html",
  styleUrls: ["../swap-form/fields.css", "../swap-form/field-box.css", "../address-field.css", "../send-form.css", "./faucet-claim.css"],
})
export class FaucetClaim {
  private readonly faucets = inject(Faucets);
  private readonly server = inject(ServerStatus);
  private readonly destroyed = inject(DestroyRef);
  private readonly addressField = viewChild<ElementRef<HTMLTextAreaElement>>("addressField");
  private readonly result = viewChild<ElementRef<HTMLElement>>("result");
  private readonly turnstile = viewChild(Turnstile);
  private readonly amounts = toSignal(this.faucets.amounts());
  private readonly addresses = signal<Partial<Record<AssetCode, string>>>({});

  readonly asset = model.required<AssetCode>();
  readonly done = output();

  protected readonly texts = inject(Texts);
  protected readonly assets = offer.assets;
  protected readonly networks = offer.networks;
  protected readonly addressMaxLength = config.addressMaxLength;
  protected readonly address = computed(() => this.addresses()[this.asset()] ?? "");
  protected readonly amount = computed(() => this.amounts()?.[this.asset()] ?? "");
  protected readonly isSending = signal(false);
  protected readonly sent = signal<Sent | null>(null);
  private readonly refusal = linkedSignal<string, { code: Refusal } | null>({
    source: () => [this.asset(), this.address()].join(),
    computation: () => null,
  });

  private readonly addressRefusal = computed(() => {
    const refusal = this.refusal();

    return refusal && addressRefusals.includes(refusal.code) ? refusal : null;
  });

  protected readonly addressError = computed(() => {
    const texts = this.texts.current();

    switch (this.addressRefusal()?.code) {
      case "MISSING_ADDRESS":
        return texts.faucet.missingAddress;
      case "VALIDATION":
        return texts.swapOrder.invalidAddress(this.networks[this.asset()].chain);
      case "FAUCET_LIMIT":
        return texts.faucet.limit;
      default:
        return "";
    }
  });
  protected readonly message = computed(() => {
    const texts = this.texts.current();

    switch (this.refusal()?.code) {
      case "FAUCET_EMPTY":
        return texts.faucet.empty;
      case "BOT_CHECK":
        return texts.swapOrder.botCheck;
      case "PROVIDER_DOWN":
        return texts.swapOrder.providerDown(this.networks[this.asset()].chain);
      case "RATE_LIMITED":
        return texts.tooManyAttempts;
      case "NO_ANSWER":
        return this.server.isStarting() ? "" : texts.serverStarting;
      default:
        return "";
    }
  });

  constructor() {
    afterRenderEffect(() => this.result()?.nativeElement.focus());
    afterRenderEffect(() => {
      if (this.addressRefusal()) {
        this.addressField()?.nativeElement.focus();
      }
    });
  }

  protected choose(code: string): void {
    const chosen = this.assets.find((asset) => asset === code);

    if (chosen) {
      this.asset.set(chosen);
    }
  }

  protected typeAddress(field: HTMLTextAreaElement): void {
    const address = takeAddress(field);

    this.addresses.update((addresses) => ({ ...addresses, [this.asset()]: address }));
  }

  protected submit(event: Event): void {
    event.preventDefault();

    if (this.isSending()) {
      return;
    }

    this.refusal.set(null);

    if (this.address()) {
      this.send(this.asset(), this.address());
    } else {
      this.refuse("MISSING_ADDRESS");
    }
  }

  private send(asset: AssetCode, address: string): void {
    this.isSending.set(true);
    this.turnstile()
      ?.nextToken()
      .pipe(
        timeout({ first: config.turnstileTimeoutMs, with: () => of(null) }),
        concatMap((token) => this.claim(asset, address, token)),
        map((grant) => ({ ...grant, address })),
        takeUntilDestroyed(this.destroyed),
      )
      .subscribe({
        next: (sent) => this.succeed(sent),
        error: (error: unknown) => this.failed(error instanceof HttpErrorResponse ? error.error : error),
      });
  }

  private claim(asset: AssetCode, address: string, token: string | null): Observable<Grant> {
    if (token === null) {
      return throwError(() => noToken);
    }

    return this.faucets.claim({ asset, address, ...(Object.fromEntries([["turnstile_token", token]]) as Pick<NewClaim, "turnstile_token">) });
  }

  private succeed(sent: Sent): void {
    this.sent.set(sent);
    this.isSending.set(false);
  }

  private failed(answer: unknown): void {
    const refusal = (answer as Partial<ErrorBody> | null)?.code ?? "NO_ANSWER";

    this.isSending.set(false);
    this.turnstile()?.reset();

    if (refusal === "NO_ANSWER") {
      this.server.check();
    }

    this.refuse(refusal);
  }

  private refuse(code: Refusal): void {
    this.refusal.set({ code });
  }
}
