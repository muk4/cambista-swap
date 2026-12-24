import { afterNextRender, Component, computed, ElementRef, Injector, inject, input, linkedSignal, output, signal, viewChild } from "@angular/core";
import { takeAddress } from "../address";
import { offer } from "../api/schema";
import { config } from "../config";
import { type NewSwap, Swaps } from "../swaps";
import { Texts } from "../texts/texts";
import type { AssetCode, RateType, Shortage } from "./quotes";
import type { Refusal } from "./refusal";
import { type CreateSwap, SendSwap } from "./send-swap";

type Side = "payout" | "refund";
type AddressError = "missing" | "invalid" | null;

interface Errors {
  payout: AddressError;
  refund: AddressError;
  network: boolean;
}

type Order = Omit<NewSwap, "turnstile_token">;

@Component({
  selector: "app-swap-order",
  imports: [SendSwap],
  templateUrl: "./swap-order.html",
  styleUrls: ["./fields.css", "../address-field.css", "../send-form.css", "./swap-order.css"],
})
export class SwapOrder {
  private readonly swaps = inject(Swaps);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly sender = viewChild.required(SendSwap);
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

  protected readonly texts = inject(Texts);
  protected readonly networks = offer.networks;
  protected readonly addressMaxLength = config.addressMaxLength;
  protected readonly isConfirmed = linkedSignal({ source: this.deposit, computation: () => false });
  protected readonly errors = linkedSignal<string, Errors>({
    source: this.pair,
    computation: () => ({ payout: null, refund: null, network: false }),
  });
  protected readonly payoutAddress = computed(() => this.addresses()[this.payout()] ?? "");
  protected readonly refundAddress = computed(() => this.addresses()[this.deposit()] ?? "");
  protected readonly payoutError = computed(() => this.addressError("payout", this.payout()));
  protected readonly refundError = computed(() => this.addressError("refund", this.deposit()));
  protected readonly create = computed<CreateSwap>(() => {
    const { body } = this.order();

    return (token) => this.swaps.create({ ...body, ...(Object.fromEntries([["turnstile_token", token]]) as Pick<NewSwap, "turnstile_token">) });
  });
  protected readonly question = computed(() => [this.pair(), this.rateType(), this.amount()].join());
  protected readonly known = computed(() => this.knownOutage() ?? this.knownShortage());

  protected typeAddress(field: HTMLTextAreaElement, asset: AssetCode, side: Side): void {
    const address = takeAddress(field);

    this.addresses.update((addresses) => ({ ...addresses, [asset]: address }));
    this.errors.update((errors) => ({ ...errors, [side]: null }));
  }

  protected confirm(isConfirmed: boolean): void {
    this.isConfirmed.set(isConfirmed);
    this.errors.update((errors) => ({ ...errors, network: false }));
  }

  protected submit(event: Event): void {
    event.preventDefault();

    if (this.sender().isSending()) {
      return;
    }

    const errors: Errors = {
      payout: this.payoutAddress() ? null : "missing",
      refund: this.refundAddress() ? null : "missing",
      network: !this.isConfirmed(),
    };

    this.sender().forgetRefusal();
    this.errors.set(errors);

    if (this.amount() === undefined) {
      this.amountRefused.emit();
      this.focusFirstError();
    } else if (errors.payout || errors.refund || errors.network) {
      this.focusFirstError();
    } else {
      this.sender().send();
    }
  }

  protected markRefused(fields: string[]): void {
    this.markFields(fields);
    this.focusFirstError();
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

  private addressError(side: Side, asset: AssetCode): string {
    const error = this.errors()[side];
    const order = this.texts.current().swapOrder;

    if (!error) {
      return "";
    }

    return error === "missing" ? order.missingAddress[side] : order.invalidAddress(this.networks[asset].chain);
  }
}
