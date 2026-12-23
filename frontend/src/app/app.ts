import { Component } from "@angular/core";
import { RouterOutlet } from "@angular/router";
import { Header } from "./header/header";
import { TestNetworkBar } from "./test-network-bar/test-network-bar";

@Component({
  selector: "app-root",
  imports: [Header, RouterOutlet, TestNetworkBar],
  template: `
    <app-header />
    <app-test-network-bar />
    <main>
      <router-outlet />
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
