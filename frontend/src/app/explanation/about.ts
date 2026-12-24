import { Component, inject } from "@angular/core";
import { config } from "../config";
import { Texts } from "../texts/texts";
import { ServiceWallets } from "../wallets/service-wallets";

@Component({
  selector: "app-about",
  imports: [ServiceWallets],
  template: `
    @let page = texts.current().about;
    <h1>{{ page.title }}</h1>
    <p>{{ page.description }}</p>
    <a class="primary" [href]="repositoryUrl">{{ page.code }}</a>
    <app-service-wallets />
  `,
  styleUrls: ["./page.css", "./about.css"],
})
export class About {
  protected readonly texts = inject(Texts);
  protected readonly repositoryUrl = config.repositoryUrl;
}
