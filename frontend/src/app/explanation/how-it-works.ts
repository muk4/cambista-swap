import { ViewportScroller } from "@angular/common";
import { afterNextRender, Component, inject } from "@angular/core";
import { ActivatedRoute, RouterLink } from "@angular/router";
import { config } from "../config";
import { PageLink } from "../page-link";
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
