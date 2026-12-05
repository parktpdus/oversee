// 빌드 시점에 저장소의 data/를 읽는다. 사건은 validate.py --ci가 만든 manifest에 있는 것만 싣는다.
import fs from "node:fs";
import path from "node:path";
import type { ArticleAnalysis, OverseeEvent, OverseeOutlet, OverseeQueue, OverseeCorrections, OverseeRunLog } from "../generated/types";

export const ROOT = process.env.OVERSEE_ROOT || path.resolve(process.cwd(), "..");
const DATA = path.join(ROOT, "data");
const SAMPLE = process.env.OVERSEE_SAMPLE === "1";

function readJSON<T>(p: string, fallback: T): T {
  try {
    return JSON.parse(fs.readFileSync(p, "utf8")) as T;
  } catch {
    return fallback;
  }
}

export type Derived = {
  outlets_covering: string[];
  coverage_by_outlet: Record<string, Record<string, { status: string; article_id: string; note?: string; significance?: string }>>;
  blindspot: { not_covered: string[]; collection_unavailable: string[]; skew: null | { side: string; share: number; other_side_active: number; other_side_covering: number }; scope_note: string };
  lean_distribution: Record<string, number>;
  headlines: { article_id: string; outlet_id: string; title: string; published_at: string; analyzed: boolean; verdict?: string; reason?: string; lean_value: number | null; lean_group: string }[];
  articles: Record<string, { sentence_stats: Record<string, number>; source_balance: { total_sentences: number; by_stance: Record<string, number>; anonymous_sentences: number; anonymous_ratio: number | null }; alignment: { axis: string; article: number; reputation: number | null; verdict: string }[]; deviates: boolean; quality_total: number }>;
  fact_status_counts: Record<string, number>;
};
export type Ev = OverseeEvent & { derived?: Derived; sample?: boolean };

export type Observed = {
  n_articles: number;
  n_events: number;
  sample_min: number;
  axes: Record<string, { mean: number | null; n: number; insufficient: boolean }>;
  metrics: { anonymous_source_ratio?: number | null; headline_exaggeration_rate?: number | null; omission_rate?: number | null; corrections?: number; deviation_count?: number; quality_mean?: Record<string, number> };
  deviations: { event_id: string; article_id: string; title: string; axis: string; article: number; reputation: number | null; note?: string }[];
  recent_articles: { event_id: string; event_title: string; article_id: string; title: string; published_at: string; headline: string; framing: string[] }[];
};
export type Outlet = OverseeOutlet & { observed?: Observed };

export type OutletIndexEntry = {
  id: string;
  name: string;
  category: string;
  active: boolean;
  international_only: boolean;
  text_access: string | null;
  text_access_reason: string | null;
  inactive_reason: string | null;
  verified: string | null;
  collection: string[];
  last_collect_ok_at: string | null;
  has_profile: boolean;
};

let _events: Ev[] | null = null;

/** CI 실시간 재검증이 찾은 '분석 뒤 원문이 바뀐 기사'(validate.py live_ref, DECISIONS D-017) */
export interface Drift {
  analyzed_text_fetched_at?: string | null;
  analyzed_sentences?: number;
  rechecked_sentences?: number;
  added?: number;
  removed?: number;
  rechecked_at?: string;
  extractor_changed?: boolean;
  quoted_sentences_unchanged?: boolean;
  title_changed?: boolean;
  current_title?: string | null;
}
export function manifest(): { publishable: string[]; excluded: Record<string, string[]>; generated_at?: string; live?: boolean; drift?: Record<string, Record<string, Drift>>; ci_verified_at?: Record<string, string> } {
  return readJSON(path.join(process.cwd(), "src", "generated", "manifest.json"), { publishable: [], excluded: {} });
}

export function events(): Ev[] {
  if (_events) return _events;
  const pub = new Set(manifest().publishable);
  const dir = path.join(DATA, "events");
  const list: Ev[] = [];
  if (fs.existsSync(dir)) {
    for (const f of fs.readdirSync(dir).filter((x) => x.endsWith(".json")).sort()) {
      const ev = readJSON<Ev | null>(path.join(dir, f), null);
      if (ev && pub.has(ev.id) && ev.status === "published" && !ev.synthetic) list.push(ev);
    }
  }
  if (SAMPLE) {
    // 개발용 샘플(가상 사건). 배포 빌드에서는 OVERSEE_SAMPLE을 켜지 않는다.
    const fx = readJSON<Ev | null>(path.join(process.cwd(), "src", "generated", "sample-event.json"), null);
    if (fx) list.push({ ...fx, sample: true });
  }
  list.sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1));
  _events = list;
  return list;
}

export function getEvent(id: string): Ev | undefined {
  return events().find((e) => e.id === id);
}

let _outlets: Record<string, Outlet> | null = null;
export function outlets(): Record<string, Outlet> {
  if (_outlets) return _outlets;
  const dir = path.join(DATA, "outlets");
  const map: Record<string, Outlet> = {};
  if (fs.existsSync(dir)) {
    for (const f of fs.readdirSync(dir).filter((x) => x.endsWith(".json"))) {
      const o = readJSON<Outlet | null>(path.join(dir, f), null);
      if (o) map[o.id] = o;
    }
  }
  _outlets = map;
  return map;
}

export function outletIndex(): OutletIndexEntry[] {
  return readJSON<{ outlets: OutletIndexEntry[] }>(path.join(DATA, "index", "outlets.json"), { outlets: [] }).outlets;
}

export function outletName(id: string): string {
  return outlets()[id]?.name || outletIndex().find((o) => o.id === id)?.name || id;
}

export function politicsLean(id: string): number | null {
  const v = outlets()[id]?.reputation?.axes?.politics?.value;
  return v === undefined ? null : (v as number | null);
}

export function queue(): OverseeQueue {
  return readJSON(path.join(DATA, "queue.json"), { requests: [] });
}

export function corrections(): OverseeCorrections {
  return readJSON(path.join(DATA, "corrections.json"), { corrections: [] });
}

export function latestRuns(n = 10): OverseeRunLog[] {
  const dir = path.join(DATA, "runs");
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir)
    .filter((f) => f.endsWith(".json"))
    .sort()
    .reverse()
    .slice(0, n)
    .map((f) => readJSON<OverseeRunLog | null>(path.join(dir, f), null))
    .filter((x): x is OverseeRunLog => !!x);
}

export type SymmetryReport = {
  date: string;
  pairs_total: number;
  pairs_asymmetric: number;
  harshness_by_favored_side: Record<string, number>;
  errors: string[];
  note: string;
  pairs: { pair: string; axis?: string; complete: boolean; flags?: string[]; asymmetric?: boolean; a?: any; b?: any }[];
};
export function symmetryReports(): SymmetryReport[] {
  const dir = path.join(DATA, "symmetry");
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir)
    .filter((f) => f.endsWith(".json"))
    .sort()
    .reverse()
    .map((f) => readJSON<SymmetryReport | null>(path.join(dir, f), null))
    .filter((x): x is SymmetryReport => !!x);
}

export function readRepoFile(rel: string): string {
  try {
    return fs.readFileSync(path.join(ROOT, rel), "utf8");
  } catch {
    return "";
  }
}

export function articleById(ev: Ev, id: string): ArticleAnalysis | undefined {
  return ev.articles.find((a) => a.id === id);
}

export const REPO = process.env.PUBLIC_REPO || "OWNER/oversee";
