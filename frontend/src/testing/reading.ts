function read(element: Element | null): string {
  return element?.textContent?.replace(/\s+/gu, " ").trim() ?? "";
}

export function reading(page: HTMLElement) {
  function text(selector: string): string {
    return read(page.querySelector(selector));
  }

  function texts(selector: string): string[] {
    return [...page.querySelectorAll(selector)].map(read);
  }

  function lines(selector: string): string[] {
    return [...page.querySelectorAll(selector)].map((line) => [...line.children].map(read).join(" "));
  }

  return { text, texts, lines };
}
