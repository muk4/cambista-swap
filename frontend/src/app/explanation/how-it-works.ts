import { ViewportScroller } from "@angular/common";
import { afterNextRender, Component, computed, inject } from "@angular/core";
import { ActivatedRoute, RouterLink } from "@angular/router";
import { config } from "../config";
import { PageLink } from "../page-link";
import { IS_BITCOIN_ON } from "../swap-form/offered-assets";
import { Texts } from "../texts/texts";

@Component({
  selector: "app-how-it-works",
  imports: [PageLink, RouterLink],
  templateUrl: "./how-it-works.html",
  styleUrls: ["./page.css", "./how-it-works.css"],
})
export class HowItWorks {
  protected readonly texts = inject(Texts);
  protected readonly sepoliaFaucetsUrl = config.sepoliaFaucetsUrl;
  protected readonly solanaFaucetUrl = config.solanaFaucetUrl;
  protected readonly signetFaucetsUrl = config.signetFaucetsUrl;
  protected readonly isBitcoinOn = inject(IS_BITCOIN_ON);
  protected readonly steps = computed(() => {
    const page = this.texts.current().howItWorks;

    return page.steps.map((step, place) => (this.isBitcoinOn && place === 2 ? page.confirmationWithBitcoin : step));
  });
  protected readonly wallets = computed(() => {
    const { wallets, bitcoinWallet } = this.texts.current().howItWorks.setup;

    return this.isBitcoinOn ? [...wallets, bitcoinWallet] : wallets;
  });

  constructor() {
    const { fragment } = inject(ActivatedRoute).snapshot;
    const viewport = inject(ViewportScroller);

    afterNextRender(() => {
      if (fragment) {
        viewport.scrollToAnchor(fragment);
      }
    });
  }
}
