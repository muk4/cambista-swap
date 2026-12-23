import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import generateTypes, { astToString } from "openapi-typescript";

const output = "frontend/src/app/api/schema.ts";
const isCheck = process.argv.includes("--check");
const uvMode = isCheck ? "--no-sync" : "--locked";

const described = execFileSync("uv", ["run", uvMode, "--directory", "backend", "python", "-m", "cambista.tools.openapi"], {
  encoding: "utf8",
});
const { schema, offer } = JSON.parse(described);
const types = astToString(await generateTypes(schema));
const generated = `${types}\nexport const offer = ${JSON.stringify(offer, null, 2)} as const;\n`;

if (!isCheck) {
  mkdirSync(dirname(output), { recursive: true });
  writeFileSync(output, generated);
} else if (!existsSync(output) || readFileSync(output, "utf8") !== generated) {
  console.error(`${output} is out of date. Run "npm run api:types" and commit the result.`);
  process.exitCode = 1;
}
