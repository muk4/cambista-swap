import { HttpErrorResponse } from "@angular/common/http";
import {
  afterNextRender,
  Component,
  computed,
  DestroyRef,
  ElementRef,
  Injector,
  inject,
  input,
  linkedSignal,
  output,
  signal,
  viewChild,
} from "@angular/core";
import { takeUntilDestroyed, toObservable } from "@angular/core/rxjs-interop";
import { Router } from "@angular/router";
import { concatMap, defaultIfEmpty, EMPTY, filter, type Observable, of, takeUntil, throwError, timeout } from "rxjs";
import { type components, offer } from "../api/schema";
import { config } from "../config";
import { RateLimit } from "../rate-limit";
import { ServerStatus } from "../server-status";
import { type NewSwap, type Swap, Swaps } from "../swaps";
import { Texts } from "../texts/texts";
import { Turnstile } from "../turnstile/turnstile";
import type { AssetCode, RateType, Shortage } from "./quotes";

type ErrorBody = components["schemas"]["ErrorBody"];
type Side = "payout" | "refund";
type AddressError = "missing" | "invalid" | null;

interface Errors {
  payout: AddressError;
  refund: AddressError;
  network: boolean;
}

type Order = Omit<NewSwap, "turnstile_token">;
type Refusal =
  | { code: "BOT_CHECK" | "NO_ANSWER" | "RATE_LIMITED" | "SWAP_LIMIT" }
  | { code: "PROVIDER_DOWN"; asset: AssetCode }
  | { code: "NO_LIQUIDITY"; shortage: Shortage };

const noToken: Partial<ErrorBody> = { code: "BOT_CHECK" };

function refusalFrom(body: Partial<ErrorBody> | null): Refusal {
  const { asset = "", maximum = null } = body?.params ?? {};

  switch (body?.code) {
    case "BOT_CHECK":
    case "RATE_LIMITED":
    case "SWAP_LIMIT":
      return { code: body.code };
    case "PROVIDER_DOWN":
      return { code: "PROVIDER_DOWN", asset: asset as AssetCode };
    case "NO_LIQUIDITY":
      return { code: "NO_LIQUIDITY", shortage: { asset, maximum } };
    default:
      return { code: "NO_ANSWER" };
  }
}

@Component({
  selector: "app-swap-order",
  imports: [Turnstile],
  templateUrl: "./swap-order.html",
  styleUrls: ["./fields.css", "../address-field.css", "./swap-order.css"],
})
export class SwapOrder {
  private readonly swaps = inject(Swaps);
  private readonly router = inject(Router);
  private readonly server = inject(ServerStatus);
  private readonly rateLimit = inject(RateLimit);
  private readonly destroyed = inject(DestroyRef);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly turnstile = viewChild.required(Turnstile);
  private readonly addresses = signal<Partial<Record<AssetCode, string>>>({});

  readonly deposit = input.required<AssetCode>();
  readonly payout = input.required<AssetCode>();
  readonly rateType = input.required<RateType>();
  readonly amount = input.required<string | undefined>();
  readonly shortage = input.required<Shortage | null>();
  readonly downNetwork = input.required<AssetCode | null>();
  readonly amountRefused = output();

  private readonly pair = computed(() => [this.deposit(), this.payout()].join());

  private readonly order = computed(() => ({
    isConfirmed: this.isConfirmed(),
    body: Object.fromEntries([
      ["deposit_asset", this.deposit()],
      ["payout_asset", this.payout()],
      ["rate_type", this.rateType()],
      ["amount", this.amount()],
      ["payout_address", this.addresses()[this.payout()] ?? ""],
      ["refund_address", this.addresses()[this.deposit()] ?? ""],
    ]) as Order,
  }));
  private readonly orders = toObservable(this.order);

  protected readonly texts = inject(Texts);
  protected readonly networks = offer.networks;
  protected readonly addressMaxLength = config.addressMaxLength;
  protected readonly isSending = signal(false);
  protected readonly isConfirmed = linkedSignal({ source: this.deposit, computation: () => false });
  protected readonly errors = linkedSignal<string, Errors>({
    source: this.pair,
    computation: () => ({ payout: null, refund: null, network: false }),
  });
  private readonly refusal = linkedSignal<string, Refusal | null>({
    source: () => [this.pair(), this.rateType(), this.amount()].join(),
    computation: () => null,
  });

  protected readonly payoutAddress = computed(() => this.addresses()[this.payout()] ?? "");
  protected readonly refundAddress = computed(() => this.addresses()[this.deposit()] ?? "");
  protected readonly payoutError = computed(() => this.addressError("payout", this.payout()));
  protected readonly refundError = computed(() => this.addressError("refund", this.deposit()));
  protected readonly message = computed(() => {
    const refusal: Refusal | null = this.rateLimit.isReached()
      ? { code: "RATE_LIMITED" }
      : (this.refusal() ?? this.knownOutage() ?? this.knownShortage());
    const texts = this.texts.current();

    switch (refusal?.code) {
      case "RATE_LIMITED":
        return texts.tooManyAttempts;
      case "PROVIDER_DOWN":
        return texts.swapOrder.providerDown(this.networks[refusal.asset].chain);
      case "BOT_CHECK":
        return texts.swapOrder.botCheck;
      case "NO_ANSWER":
        return this.server.isStarting() ? "" : texts.serverStarting;
      case "SWAP_LIMIT":
        return texts.swapOrder.swapLimit;
      case "NO_LIQUIDITY":
        return this.shortageText(refusal.shortage);
      default:
        return "";
    }
  });

  protected typeAddress(field: HTMLTextAreaElement, asset: AssetCode, side: Side): void {
    const address = field.value.replace(/\s/gu, "");

    if (address !== field.value) {
      field.value = address;
    }

    this.addresses.update((addresses) => ({ ...addresses, [asset]: address }));
    this.errors.update((errors) => ({ ...errors, [side]: null }));
  }

  protected confirm(isConfirmed: boolean): void {
    this.isConfirmed.set(isConfirmed);
    this.errors.update((errors) => ({ ...errors, network: false }));
  }

  protected submit(event: Event): void {
    event.preventDefault();

    if (this.isSending()) {
      return;
    }

    const errors: Errors = {
      payout: this.payoutAddress() ? null : "missing",
      refund: this.refundAddress() ? null : "missing",
      network: !this.isConfirmed(),
    };

    this.refusal.set(null);
    this.errors.set(errors);

    if (this.amount() === undefined) {
      this.amountRefused.emit();
      this.focusFirstError();
    } else if (errors.payout || errors.refund || errors.network) {
      this.focusFirstError();
    } else {
      this.send();
    }
  }

  private send(): void {
    const order = this.order();

    this.isSending.set(true);
    this.turnstile()
      .nextToken()
      .pipe(
        timeout({ first: config.turnstileTimeoutMs, with: () => of(null) }),
        takeUntil(this.orders.pipe(filter((current) => current !== order))),
        defaultIfEmpty(undefined),
        concatMap((token) => this.create(order.body, token)),
        takeUntilDestroyed(this.destroyed),
      )
      .subscribe({
        next: (swap) => this.router.navigate(["/swap", swap.id]),
        error: (error: unknown) => this.refused(error instanceof HttpErrorResponse ? error.error : error),
      });
  }

  private create(order: Order, token: string | null | undefined): Observable<Swap> {
    if (token === undefined) {
      this.isSending.set(false);

      return EMPTY;
    }

    if (token === null) {
      return throwError(() => noToken);
    }

    return this.swaps.create({ ...order, ...(Object.fromEntries([["turnstile_token", token]]) as Pick<NewSwap, "turnstile_token">) });
  }

  private refused(answer: unknown): void {
    const body = answer as Partial<ErrorBody> | null;

    this.isSending.set(false);
    this.turnstile().reset();

    if (body?.code === "VALIDATION") {
      this.markFields(body.fields ?? []);
      this.focusFirstError();

      return;
    }

    const refusal = refusalFrom(body);

    if (refusal.code === "NO_ANSWER") {
      this.server.check();
    }

    this.refusal.set(refusal);
  }

  private focusFirstError(): void {
    const find = () => this.host.nativeElement.closest("app-swap-form")?.querySelector<HTMLElement>("[aria-invalid=true]");

    afterNextRender(() => find()?.focus(), { injector: this.injector });
  }

  private markFields(fields: string[]): void {
    if (fields.includes("amount")) {
      this.amountRefused.emit();
    }

    this.errors.update((errors) => ({
      ...errors,
      payout: fields.includes("payout_address") ? "invalid" : null,
      refund: fields.includes("refund_address") ? "invalid" : null,
    }));
  }

  private knownOutage(): Refusal | null {
    const asset = this.downNetwork();

    return asset && { code: "PROVIDER_DOWN", asset };
  }

  private knownShortage(): Refusal | null {
    const shortage = this.shortage();

    return shortage && { code: "NO_LIQUIDITY", shortage };
  }

  private shortageText({ asset, maximum }: Shortage): string {
    const order = this.texts.current().swapOrder;

    return maximum === null ? order.outOfFunds(asset) : order.notEnoughFunds(asset, `${maximum} ${this.deposit()}`);
  }

  private addressError(side: Side, asset: AssetCode): string {
    const error = this.errors()[side];
    const order = this.texts.current().swapOrder;

    if (!error) {
      return "";
    }

    return error === "missing" ? order.missingAddress[side] : order.invalidAddress(this.networks[asset].chain);
  }
}
