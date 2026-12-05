// 게시 가능한 사건 목록 생성: validate.py --ci 를 돌려 검증 스탬프·해시·규칙을 통과한 사건만 싣는다.
// Python이 없거나 검증기가 전역 오류로 실패하면 빌드를 멈춘다(검증 안 된 데이터는 게시하지 않는다).
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const ROOT = path.resolve(import.meta.dirname, "..", "..");
const OUT = path.resolve(import.meta.dirname, "..", "src", "generated", "manifest.json");
const candidates = [process.env.PYTHON, path.join(ROOT, ".venv", "bin", "python"), "python3", "python"].filter(Boolean);
// 게시 판정 전에 집계(derived·인덱스)를 CI가 직접 다시 계산한다(사건 파일에 적힌 derived를 믿지 않는다).
// 기본은 실시간 재검증(--live): CI 전용 장부에 없는 사건은 원문·1차 자료를 다시 받아 전체 검증한 뒤에만 게시한다.
// 개발용 빌드에서만 OVERSEE_LIVE=0으로 끈다(그때는 사이트 상단에 '개발 빌드'로 표시된다).
const LIVE = process.env.OVERSEE_LIVE !== "0";
const LEDGER = process.env.OVERSEE_LEDGER || path.resolve(import.meta.dirname, "..", ".ci-ledger", "ledger.json");
fs.mkdirSync(path.dirname(LEDGER), { recursive: true });
let ok = false;
for (const py of candidates) {
  // --no-prune: 빌드 중에는 기사 메타 인덱스를 지우지 않는다(검증이 제목 대조에 쓴다).
  const agg = spawnSync(py, [path.join(ROOT, "scripts", "aggregate.py"), "--no-prune"], { cwd: ROOT, encoding: "utf8" });
  if (agg.error) continue;
  process.stdout.write(agg.stdout || "");
  const vargs = [path.join(ROOT, "scripts", "validate.py"), "--ci", "--quiet", "--manifest", OUT];
  if (LIVE) vargs.push("--live", "--ledger", LEDGER);
  const r = spawnSync(py, vargs, { cwd: ROOT, encoding: "utf8", timeout: 1000 * 60 * 30 });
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
m.live = LIVE;
fs.writeFileSync(OUT, JSON.stringify(m, null, 1));
console.log(`manifest: 게시 가능 ${m.publishable.length}개, 제외 ${Object.keys(m.excluded).length}개 (실시간 재검증 ${LIVE ? "켬" : "끔(개발 빌드)"})`);
