import { Component } from "@angular/core";
import { Header } from "./header/header";
import { ServerNotice } from "./server-notice/server-notice";
import { TestNetworkBar } from "./test-network-bar/test-network-bar";

@Component({
  selector: "app-root",
  imports: [Header, TestNetworkBar, ServerNotice],
  template: `
    <app-header />
    <app-test-network-bar />
    <main>
      <app-server-notice />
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
