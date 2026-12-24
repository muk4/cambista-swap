import { readFileSync } from "node:fs";

const indexPath = new URL("../../frontend/dist/frontend/browser/index.html", import.meta.url);
const linkPattern = /<(?:link|script)\b[^>]*?\s(?:href|src)="([^"]*)"/gu;
const absolutePattern = /^(?:\/|https:)/u;

const links = [...readFileSync(indexPath, "utf8").matchAll(linkPattern)].map(([, link]) => link);
const relative = links.filter((link) => !absolutePattern.test(link));

if (links.length === 0) {
  console.error("index.html: no links found, the check cannot see what the build emits");
  process.exitCode = 1;
}

for (const link of relative) {
  console.error(`index.html: relative link ${link} breaks on a nested address`);
  process.exitCode = 1;
}
