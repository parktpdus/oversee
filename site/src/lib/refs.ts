// 증거 참조(EvidenceRef) 해석: F3 · P1 · P1#e1 · {기사ID} · {기사ID}#q1 · {기사ID}#h · {기사ID}@s14
import type { Ev } from "./data";
import { outletName } from "./data";

export type ResolvedRef = {
  ref: string;
  kind: "fact" | "primary" | "excerpt" | "article" | "quote" | "headline" | "sentence" | "unknown";
  label: string;
  short: string;
  text?: string;
  href?: string;
  external?: boolean;
  outlet?: string;
};

const RE = /^(F\d+|P\d+(?:#e\d+)?|([a-z][a-z0-9]{1,20})-[0-9a-f]{10})(?:#q(\d)|@s(\d+)|#(h))?$/;

export function articleAnchor(id: string) {
  return `art-${id}`;
}

export function resolveRef(ev: Ev, ref: string): ResolvedRef {
  const m = RE.exec(ref);
  if (!m) return { ref, kind: "unknown", label: ref, short: ref };
  if (ref.startsWith("F")) {
    const f = ev.facts.find((x) => x.id === ref);
    return { ref, kind: "fact", label: `사실 ${ref}`, short: ref, text: f?.text, href: `#fact-${ref}` };
  }
  if (ref.startsWith("P")) {
    const [pid, ex] = ref.split("#");
    const p = ev.primary_sources.find((x) => x.id === pid);
    if (ex) {
      const e = p?.excerpts?.find((x) => x.id === ex);
      return { ref, kind: "excerpt", label: `1차 자료 ${pid}`, short: ref.replace("#", "·"), text: e ? `${p?.title}: “${e.text}”` : p?.title, href: `#src-${pid}` };
    }
    return { ref, kind: "primary", label: `1차 자료 ${pid}`, short: pid, text: p?.title, href: `#src-${pid}` };
  }
  const aid = ref.split(/[#@]/)[0];
  const art = ev.articles.find((a) => a.id === aid);
  const rel = ev.related_articles.find((a) => a.id === aid);
  const base = art || rel;
  const oname = base ? outletName(base.outlet_id) : aid;
  if (m[3]) {
    const q = art?.quotes.find((x) => x.id === `q${m[3]}`);
    return { ref, kind: "quote", label: `${oname} 인용 q${m[3]}`, short: `${oname}·인용${m[3]}`, text: q ? `“${q.text}”` : undefined, href: `#q-${aid}-q${m[3]}`, outlet: base?.outlet_id };
  }
  if (m[5]) {
    return { ref, kind: "headline", label: `${oname} 제목`, short: `${oname}·제목`, text: base ? `“${base.title}”` : undefined, href: `#${articleAnchor(aid)}`, outlet: base?.outlet_id };
  }
  if (m[4]) {
    const n = Number(m[4]) + 1;
    return { ref, kind: "sentence", label: `${oname} ${n}번째 문장`, short: `${oname}·문장${n}`, text: `원문 ${n}번째 문장(저작권 보호를 위해 문장은 싣지 않음 — 원문에서 확인)`, href: base?.url, external: true, outlet: base?.outlet_id };
  }
  return { ref, kind: "article", label: `${oname} 기사`, short: oname, text: base ? `“${base.title}”` : undefined, href: base?.url, external: true, outlet: base?.outlet_id };
}
