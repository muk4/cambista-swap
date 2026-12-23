import { Component } from "@angular/core";
import { Header } from "./header/header";
import { SwapForm } from "./swap-form/swap-form";
import { TestNetworkBar } from "./test-network-bar/test-network-bar";

@Component({
  selector: "app-root",
  imports: [Header, TestNetworkBar, SwapForm],
  template: `
    <app-header />
    <app-test-network-bar />
    <main>
      <app-swap-form />
    </main>
  `,
  styles: `
    main {
      max-width: 38rem;
      margin: 0 auto;
      padding: 2.5rem 1.25rem;
      box-sizing: content-box;
    }
  `,
})
export class App {}
