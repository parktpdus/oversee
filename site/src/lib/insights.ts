// 사건 데이터에서 '한눈에 보기' 요약을 계산한다. 새 판단을 만들지 않고, 이미 근거와 함께 기록된 판정만 센다.
// (AI 견해 ai_view·품질 점수는 여기 쓰지 않는다. 그것들은 의견이라 AI 의견 칸에서만 보인다.)
import type { Ev } from "./data";
import { outletName, politicsLean } from "./data";
import { FRAMING, HEADLINE } from "./labels";

type Article = Ev["articles"][number];

export function shorten(text: string, n = 42): string {
  const t = text.replace(/\s+/g, " ").trim();
  return t.length > n ? t.slice(0, n - 1) + "…" : t;
}

export function factCounts(ev: Ev) {
  const c = { confirmed: 0, disputed: 0, unverified: 0 } as Record<string, number>;
  for (const f of ev.facts) c[f.status] = (c[f.status] || 0) + 1;
  return c as { confirmed: number; disputed: number; unverified: number };
}

/** 기사 하나의 판정 요약(언론사별 비교 카드·첫 화면 칩에 쓴다) */
export function articleIssues(a: Article) {
  const omitted = a.coverage.filter((c) => c.status === "omitted");
  return {
    headlineOff: a.headline.verdict !== "consistent",
    omitted,
    omittedHigh: omitted.filter((c) => c.significance === "high"),
    different: a.coverage.filter((c) => c.status === "different"),
    framing: a.framing,
  };
}

/** 평판 성향(정치 축) 순: 진보 → 중도 → 보수 → 정보 없음. 성향은 맥락으로만 쓴다(판정 근거 아님). */
export function byLean<T extends { outlet_id: string }>(items: T[]): T[] {
  const key = (o: string) => {
    const v = politicsLean(o);
    return v === null ? 99 : v;
  };
  return [...items].sort((x, y) => key(x.outlet_id) - key(y.outlet_id) || outletName(x.outlet_id).localeCompare(outletName(y.outlet_id), "ko"));
}

export interface Insight {
  level: "warn" | "ok" | "info";
  title: string;
  detail?: string;
  href?: string;
}

function names(arts: Article[]): string {
  const uniq = [...new Set(arts.map((a) => outletName(a.outlet_id)))];
  return uniq.length > 4 ? `${uniq.slice(0, 4).join(", ")} 외 ${uniq.length - 4}곳` : uniq.join(", ");
}

/** '언론사들이 갈린 지점' — 제목, 다루지 않은 중요한 사실, 다르게 전한 사실, 표현 지적 */
export function eventInsights(ev: Ev): Insight[] {
  const out: Insight[] = [];
  const arts = ev.articles;
  const n = arts.length;
  const factText = (id: string) => ev.facts.find((f) => f.id === id)?.text || id;

  // 1) 제목
  const off = arts.filter((a) => a.headline.verdict !== "consistent");
  if (off.length) {
    out.push({
      level: "warn",
      title: `제목이 본문과 어긋난 기사 ${off.length}건`,
      detail: off.map((a) => `${outletName(a.outlet_id)}(${HEADLINE[a.headline.verdict]?.ko || a.headline.verdict})`).join(", "),
      href: "#outlets",
    });
  } else if (n) {
    out.push({ level: "ok", title: `분석한 기사 ${n}건 모두 제목이 본문 내용과 맞음`, href: "#outlets" });
  }

  // 2) 중요한 사실을 다루지 않은 기사(중요도 '높음'만). 사실별로 묶는다.
  const high = new Map<string, Article[]>();
  for (const a of arts) for (const c of a.coverage) if (c.status === "omitted" && c.significance === "high") high.set(c.fact_id, [...(high.get(c.fact_id) || []), a]);
  if (high.size) {
    const top = [...high.entries()].sort((x, y) => y[1].length - x[1].length).slice(0, 2);
    for (const [fid, as] of top) out.push({ level: "warn", title: `중요한 사실을 다루지 않은 기사 ${as.length}건`, detail: `‘${shorten(factText(fid))}’ — ${names(as)}`, href: "#coverage" });
  } else if (n) {
    out.push({ level: "ok", title: "중요한 사실을 다루지 않은 기사는 없음", detail: "덜 중요한 사실을 다루지 않은 경우는 '누가 무엇을 보도했나'에 있습니다.", href: "#coverage" });
  }

  // 3) 같은 사실을 다르게 전한 경우
  const diff = new Map<string, Article[]>();
  for (const a of arts) for (const c of a.coverage) if (c.status === "different") diff.set(c.fact_id, [...(diff.get(c.fact_id) || []), a]);
  if (diff.size) {
    const total = [...diff.values()].reduce((s, v) => s + v.length, 0);
    const [fid, as] = [...diff.entries()].sort((x, y) => y[1].length - x[1].length)[0];
    out.push({ level: "info", title: `같은 사실을 다르게 전한 경우 ${total}건`, detail: `가장 많이 갈린 사실: ‘${shorten(factText(fid))}’ — ${names(as)}`, href: "#coverage" });
  }

  // 4) 표현 방식(프레이밍) 지적
  const fr = arts.filter((a) => a.framing.length > 0);
  if (fr.length) {
    out.push({
      level: "warn",
      title: `표현 방식이 지적된 기사 ${fr.length}건`,
      detail: fr.map((a) => `${outletName(a.outlet_id)}(${[...new Set(a.framing.map((t) => FRAMING[t.technique]?.ko || t.technique))].join("·")})`).join(", "),
      href: "#outlets",
    });
  } else if (n) {
    out.push({ level: "ok", title: "표현 방식이 지적된 기사는 없음", href: "#outlets" });
  }

  // 5) 출처끼리 엇갈리는 사실
  const fc = factCounts(ev);
  if (fc.disputed) out.push({ level: "info", title: `출처끼리 내용이 엇갈리는 사실 ${fc.disputed}개`, href: "#facts-disputed" });
  return out;
}

/** 첫 화면 카드용 짧은 칩 */
export function eventChips(ev: Ev): { level: "ok" | "warn" | "info"; text: string }[] {
  const fc = factCounts(ev);
  const off = ev.articles.filter((a) => a.headline.verdict !== "consistent").length;
  const high = ev.articles.filter((a) => a.coverage.some((c) => c.status === "omitted" && c.significance === "high")).length;
  const fr = ev.articles.filter((a) => a.framing.length > 0).length;
  const chips: { level: "ok" | "warn" | "info"; text: string }[] = [{ level: "ok", text: `확인된 사실 ${fc.confirmed}개` }];
  if (fc.disputed) chips.push({ level: "info", text: `엇갈리는 사실 ${fc.disputed}개` });
  chips.push(off ? { level: "warn", text: `제목 어긋남 ${off}건` } : { level: "ok", text: "제목 모두 본문과 맞음" });
  if (high) chips.push({ level: "warn", text: `중요한 사실 다루지 않음 ${high}건` });
  if (fr) chips.push({ level: "warn", text: `표현 지적 ${fr}건` });
  return chips;
}
