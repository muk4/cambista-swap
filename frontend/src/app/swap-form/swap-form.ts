import { Component, computed, inject, linkedSignal, signal } from "@angular/core";
import { toObservable, toSignal } from "@angular/core/rxjs-interop";
import { FormsModule } from "@angular/forms";
import { InputText } from "primeng/inputtext";
import { SelectButton } from "primeng/selectbutton";
import { switchMap, tap } from "rxjs";
import { readAmount, shortenAmount, withDots } from "../amount";
import { offer } from "../api/schema";
import { config } from "../config";
import { Faucet } from "../faucet/faucet";
import { ServerNotice } from "../server-notice/server-notice";
import { Texts } from "../texts/texts";
import type { Limits } from "./limits";
import { type Answer, type AssetCode, type Question, Quotes, type RateType } from "./quotes";
import { ReturnLink } from "./return-link";
import { SwapOrder } from "./swap-order";

interface Suggestion {
  asset: AssetCode;
  amount: string;
}

interface KnownLimits {
  pair: string;
  limits: Limits;
}

function isSameQuestion(one: Question, other: Question): boolean {
  return isSameTrade(one, other) && one.amount === other.amount;
}

function isSameTrade(one: Question, other: Question): boolean {
  return one.deposit === other.deposit && one.payout === other.payout && one.rateType === other.rateType;
}

function pairOf(deposit: AssetCode, payout: AssetCode): string {
  return [deposit, payout].join();
}

@Component({
  selector: "app-swap-form",
  imports: [Faucet, FormsModule, InputText, ReturnLink, SelectButton, ServerNotice, SwapOrder],
  templateUrl: "./swap-form.html",
  styleUrls: ["./fields.css", "./field-box.css", "./swap-form.css"],
})
export class SwapForm {
  private readonly quotes = inject(Quotes);
  private readonly typed = signal<string | null>(null);
  private readonly suggestion = signal<Suggestion | null>(null);
  private readonly known = signal<KnownLimits | null>(null);

  protected readonly texts = inject(Texts);
  protected readonly assets = offer.assets;
  protected readonly deposit = signal<AssetCode>(offer.assets[0]);
  protected readonly payout = signal<AssetCode>(offer.assets[1]);
  protected readonly rateType = signal<RateType>("floating");
  protected readonly amountText = computed(() => {
    const suggested = this.suggestion();

    return this.typed() ?? (suggested?.asset === this.deposit() ? suggested.amount : "");
  });
  protected readonly rates = computed(() => {
    const form = this.texts.current().swapForm;

    return [
      { value: "floating", label: form.floating(offer.feePercent.floating) },
      { value: "fixed", label: form.fixed(offer.feePercent.fixed) },
    ];
  });

  protected readonly amount = computed(() => readAmount(this.amountText()));
  protected readonly isRefused = linkedSignal({ source: () => [this.amountText(), this.deposit()].join(), computation: () => false });
  private readonly question = computed<Question>(
    () => ({ deposit: this.deposit(), payout: this.payout(), rateType: this.rateType(), amount: this.amount() }),
    { equal: isSameQuestion },
  );
  private readonly answer = toSignal(
    toObservable(this.question).pipe(
      switchMap((question) => this.quotes.watch(question)),
      tap((answer) => {
        this.keepLimits(answer);
        this.keepSuggestion(answer);
      }),
    ),
  );
  private readonly fitting = computed(() => {
    const answer = this.answer();
    const amount = this.amount();

    if (!answer || amount === undefined || !isSameTrade(answer.question, this.question())) {
      return null;
    }

    return (answer.question.amount ?? answer.quote?.depositAmount) === amount ? answer : null;
  });

  protected readonly limits = computed(() => {
    const known = this.known();

    return known?.pair === pairOf(this.deposit(), this.payout()) ? this.texts.current().swapForm.limits(known.limits, this.deposit()) : "";
  });
  protected readonly shortage = computed(() => {
    const answer = this.answer();

    if (!(answer?.shortage && isSameTrade(answer.question, this.question()))) {
      return null;
    }

    return answer.shortage.maximum === null || this.fitting() ? answer.shortage : null;
  });
  protected readonly downNetwork = computed(() => {
    const answer = this.answer();
    const isForThisPair = answer && pairOf(answer.question.deposit, answer.question.payout) === pairOf(this.deposit(), this.payout());

    return isForThisPair ? answer.downNetwork : null;
  });
  protected readonly isRejected = computed(() => {
    const isNotAnAmount = this.amountText() !== "" && this.amount() === undefined;

    return this.isRefused() || isNotAnAmount || this.fitting()?.quote === null;
  });
  protected readonly payoutText = computed(() => {
    const quote = this.fitting()?.quote;

    if (!quote) {
      return "";
    }

    const amount = shortenAmount(quote.payoutAmount, config.payoutShownDigits);

    return this.rateType() === "floating" ? `≈ ${amount}` : amount;
  });

  protected typeAmount(input: HTMLInputElement): void {
    const dotted = withDots(input.value);

    if (dotted !== input.value) {
      const caret = input.selectionStart;

      input.value = dotted;
      input.setSelectionRange(caret, caret);
    }

    this.typed.set(dotted);
  }

  protected chooseDeposit(code: string): void {
    this.choose(this.deposit, this.payout, code);
  }

  protected choosePayout(code: string): void {
    this.choose(this.payout, this.deposit, code);
  }

  private choose(side: typeof this.deposit, otherSide: typeof this.deposit, code: string): void {
    const chosen = this.assets.find((asset) => asset === code);

    if (!chosen) {
      return;
    }

    if (chosen === otherSide()) {
      otherSide.set(side());
    }

    side.set(chosen);
  }

  private keepLimits({ question, limits, shortage }: Answer): void {
    if (shortage?.maximum === null) {
      this.known.set(null);
    } else if (limits) {
      this.known.set({ pair: pairOf(question.deposit, question.payout), limits });
    }
  }

  private keepSuggestion({ question, quote }: Answer): void {
    if (this.typed() === null && question.amount === undefined && quote) {
      this.suggestion.set({ asset: question.deposit, amount: quote.depositAmount });
    }
  }
}
