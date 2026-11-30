// schemas/*.schema.json → src/generated/types.ts (사이트 타입은 스키마에서 생성한다)
import fs from "node:fs";
import path from "node:path";
import { compile } from "json-schema-to-typescript";

const ROOT = path.resolve(import.meta.dirname, "..", "..");
const SCHEMAS = path.join(ROOT, "schemas");
const OUT = path.resolve(import.meta.dirname, "..", "src", "generated", "types.ts");
const PREFIX = "https://oversee.schemas/";

// $id가 https://oversee.schemas/… 인 스키마를 네트워크 대신 로컬 파일에서 읽는다.
const localResolver = {
  order: 1,
  canRead: (file) => file.url.startsWith(PREFIX) || file.url.endsWith(".schema.json"),
  read: (file) => {
    const name = file.url.startsWith(PREFIX) ? file.url.slice(PREFIX.length) : path.basename(file.url);
    return fs.readFileSync(path.join(SCHEMAS, name.split("#")[0]), "utf8");
  },
};

const files = ["event", "outlet", "run-log", "queue", "corrections"];
let out = "/* 자동 생성 파일: site/scripts/gen-types.mjs — 직접 고치지 말 것. 원본은 schemas/*.schema.json */\n\n";
const seen = new Set();
for (const f of files) {
  const schema = JSON.parse(fs.readFileSync(path.join(SCHEMAS, `${f}.schema.json`), "utf8"));
  let ts = await compile(schema, schema.title || f, {
    bannerComment: "",
    cwd: SCHEMAS,
    declareExternallyReferenced: true,
    unreachableDefinitions: false,
    additionalProperties: false,
    $refOptions: { resolve: { oversee: localResolver, http: false } },
    style: { singleQuote: false },
  });
  // 여러 스키마가 공유 정의를 중복 선언하지 않도록 이미 나온 선언은 지운다.
  ts = ts.replace(/^export (type|interface) (\w+)[\s\S]*?(?=^export |\Z)/gm, (block, _k, name) => {
    if (seen.has(name)) return "";
    seen.add(name);
    return block;
  });
  out += `// ── ${f}.schema.json ──\n` + ts + "\n";
}
fs.mkdirSync(path.dirname(OUT), { recursive: true });
fs.writeFileSync(OUT, out);
console.log(`types.ts 생성 (${seen.size}개 선언)`);
