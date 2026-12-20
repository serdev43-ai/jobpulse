// Fails when the committed API types differ from types generated from ../openapi.json.
import { readFileSync, rmSync } from "node:fs";
const [committed, fresh] = process.argv.slice(2);
const same = readFileSync(committed, "utf8") === readFileSync(fresh, "utf8");
rmSync(fresh);
if (!same) {
  console.error(`${committed} is out of date: run \`npm run gen:api\``);
  process.exit(1);
}
