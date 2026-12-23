import { HttpErrorResponse } from "@angular/common/http";
import { Component, computed, DestroyRef, inject, input, linkedSignal, output, signal, viewChild } from "@angular/core";
import { takeUntilDestroyed } from "@angular/core/rxjs-interop";
import { Router } from "@angular/router";
import { type components, offer } from "../api/schema";
import { ServerStatus } from "../server-status";
import { type NewSwap, Swaps } from "../swaps";
import { Texts } from "../texts/texts";
import { Turnstile } from "../turnstile/turnstile";
import type { AssetCode, RateType } from "./quotes";

type ErrorBody = components["schemas"]["ErrorBody"];
type Side = "payout" | "refund";
type AddressError = "missing" | "invalid" | null;

interface Errors {
  payout: AddressError;
  refund: AddressError;
  network: boolean;
}

type Refusal = { code: "BOT_CHECK" | "NO_ANSWER" } | { code: "PROVIDER_DOWN"; asset: AssetCode };

function refusalFrom(body: Partial<ErrorBody> | null): Refusal {
  if (body?.code === "BOT_CHECK") {
    return { code: "BOT_CHECK" };
  }

  if (body?.code === "PROVIDER_DOWN") {
    const { asset } = body.params ?? {};

    return { code: "PROVIDER_DOWN", asset: asset as AssetCode };
  }

  return { code: "NO_ANSWER" };
}

@Component({
  selector: "app-swap-order",
  imports: [Turnstile],
  templateUrl: "./swap-order.html",
  styleUrls: ["./fields.css", "./swap-order.css"],
})
export class SwapOrder {
  private readonly swaps = inject(Swaps);
  private readonly router = inject(Router);
  private readonly server = inject(ServerStatus);
  private readonly destroyed = inject(DestroyRef);
  private readonly turnstile = viewChild.required(Turnstile);
  private readonly addresses = signal<Partial<Record<AssetCode, string>>>({});

  readonly deposit = input.required<AssetCode>();
  readonly payout = input.required<AssetCode>();
  readonly rateType = input.required<RateType>();
  readonly amount = input.required<string | undefined>();
  readonly amountRefused = output();

  private readonly pair = computed(() => [this.deposit(), this.payout()].join());

  protected readonly texts = inject(Texts);
  protected readonly networks = offer.networks;
  protected readonly isSending = signal(false);
  protected readonly isConfirmed = linkedSignal({ source: this.deposit, computation: () => false });
  protected readonly errors = linkedSignal<string, Errors>({
    source: this.pair,
    computation: () => ({ payout: null, refund: null, network: false }),
  });
  private readonly refusal = linkedSignal<string, Refusal | null>({ source: this.pair, computation: () => null });

  protected readonly payoutAddress = computed(() => this.addresses()[this.payout()] ?? "");
  protected readonly refundAddress = computed(() => this.addresses()[this.deposit()] ?? "");
  protected readonly payoutError = computed(() => this.addressError("payout", this.payout()));
  protected readonly refundError = computed(() => this.addressError("refund", this.deposit()));
  protected readonly message = computed(() => {
    const refusal = this.refusal();
    const texts = this.texts.current();

    switch (refusal?.code) {
      case "PROVIDER_DOWN":
        return texts.swapOrder.providerDown(this.networks[refusal.asset].chain);
      case "BOT_CHECK":
        return texts.swapOrder.botCheck;
      case "NO_ANSWER":
        return this.server.isStarting() ? "" : texts.serverStarting;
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

    const amount = this.amount();
    const errors: Errors = {
      payout: this.payoutAddress() ? null : "missing",
      refund: this.refundAddress() ? null : "missing",
      network: !this.isConfirmed(),
    };

    this.refusal.set(null);
    this.errors.set(errors);

    if (amount === undefined) {
      this.amountRefused.emit();
    } else if (!(errors.payout || errors.refund || errors.network)) {
      this.send(amount);
    }
  }

  private send(amount: string): void {
    this.isSending.set(true);
    this.swaps
      .create(
        Object.fromEntries([
          ["deposit_asset", this.deposit()],
          ["payout_asset", this.payout()],
          ["rate_type", this.rateType()],
          ["amount", amount],
          ["payout_address", this.payoutAddress()],
          ["refund_address", this.refundAddress()],
          ["turnstile_token", this.turnstile().token()],
        ]) as NewSwap,
      )
      .pipe(takeUntilDestroyed(this.destroyed))
      .subscribe({
        next: (swap) => this.router.navigate(["/swap", swap.id]),
        error: (error: unknown) => this.refused(error),
      });
  }

  private refused(error: unknown): void {
    const body = error instanceof HttpErrorResponse ? (error.error as Partial<ErrorBody> | null) : null;

    this.isSending.set(false);
    this.turnstile().reset();

    if (body?.code === "VALIDATION") {
      this.markFields(body.fields ?? []);

      return;
    }

    const refusal = refusalFrom(body);

    if (refusal.code === "NO_ANSWER") {
      this.server.check();
    }

    this.refusal.set(refusal);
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

  private addressError(side: Side, asset: AssetCode): string {
    const error = this.errors()[side];
    const order = this.texts.current().swapOrder;

    if (!error) {
      return "";
    }

    return error === "missing" ? order.missingAddress[side] : order.invalidAddress(this.networks[asset].chain);
  }
}
