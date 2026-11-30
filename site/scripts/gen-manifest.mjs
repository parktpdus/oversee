// 게시 가능한 사건 목록 생성: validate.py --ci 를 돌려 검증 스탬프·해시·규칙을 통과한 사건만 싣는다.
// Python이 없거나 검증기가 전역 오류로 실패하면 빌드를 멈춘다(검증 안 된 데이터는 게시하지 않는다).
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const ROOT = path.resolve(import.meta.dirname, "..", "..");
const OUT = path.resolve(import.meta.dirname, "..", "src", "generated", "manifest.json");
const candidates = [process.env.PYTHON, path.join(ROOT, ".venv", "bin", "python"), "python3", "python"].filter(Boolean);
let ok = false;
for (const py of candidates) {
  const r = spawnSync(py, [path.join(ROOT, "scripts", "validate.py"), "--ci", "--quiet", "--manifest", OUT], { cwd: ROOT, encoding: "utf8" });
  if (r.error) continue;
  process.stdout.write(r.stdout);
  process.stderr.write(r.stderr);
  if (r.status !== 0) {
    console.error("✗ validate.py --ci 전역 오류 — 빌드를 멈춘다(검증 안 된 데이터는 게시하지 않는다)");
    process.exit(1);
  }
  ok = true;
  break;
}
if (!ok) {
  console.error("✗ Python을 찾지 못했다. PYTHON 환경 변수를 지정하라.");
  process.exit(1);
}
if (process.env.OVERSEE_SAMPLE === "1") {
  const py = candidates.find((c) => !spawnSync(c, ["--version"]).error);
  const r = spawnSync(py, [path.join(ROOT, "scripts", "sample_event.py")], { cwd: ROOT, encoding: "utf8" });
  process.stdout.write(r.stdout || "");
  process.stderr.write(r.stderr || "");
}
const m = JSON.parse(fs.readFileSync(OUT, "utf8"));
console.log(`manifest: 게시 가능 ${m.publishable.length}개, 제외 ${Object.keys(m.excluded).length}개`);
