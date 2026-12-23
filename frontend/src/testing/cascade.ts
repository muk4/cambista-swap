function count(selector: string, pattern: RegExp): number {
  return selector.match(pattern)?.length ?? 0;
}

function specificity(selector: string): number {
  const ids = count(selector, /#[\w-]+/gu);
  const classes = count(selector, /\.[\w-]+|\[[^\]]*\]|:[\w-]+/gu);
  const types = count(selector, /(?:^|[\s>+~])[a-z]/gu);

  return ids * 10_000 + classes * 100 + types;
}

function weight(element: Element, rule: CSSStyleRule): number {
  const matching = rule.selectorText
    .split(",")
    .map((selector) => selector.trim())
    .filter((selector) => element.matches(selector));

  return Math.max(-1, ...matching.map(specificity));
}

export function cascaded(element: Element, property: string): string {
  const winner = [...document.styleSheets]
    .flatMap((sheet) => [...sheet.cssRules])
    .filter((rule): rule is CSSStyleRule => "style" in rule && "selectorText" in rule)
    .filter((rule) => rule.style.getPropertyValue(property) !== "")
    .map((rule) => ({ value: rule.style.getPropertyValue(property), weight: weight(element, rule) }))
    .filter((candidate) => candidate.weight >= 0)
    .sort((one, other) => one.weight - other.weight)
    .at(-1);

  return winner?.value ?? "";
}
