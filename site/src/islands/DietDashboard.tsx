// 내 뉴스 식단: 이 기기에서 연 기사 기록(localStorage)만으로 계산한다. 서버로 보내지 않는다.
import { useEffect, useMemo, useState } from "preact/hooks";
import { DIET_KEY, readDiet, type DietEntry } from "./DietRecorder";

type OutletInfo = { name: string; lean: number | null };
type EventHeads = { id: string; title: string; heads: { outlet: string; title: string; url: string; article: string }[] };
type Props = { outlets: Record<string, OutletInfo>; events: EventHeads[]; base: string };

const GROUPS = [
  ["progressive", "진보", "-2"],
  ["center", "중도", "0"],
  ["conservative", "보수", "2"],
  ["unknown", "정보 없음", "x"],
] as const;

function group(v: number | null | undefined) {
  if (v === null || v === undefined) return "unknown";
  return v <= -1 ? "progressive" : v >= 1 ? "conservative" : "center";
}

export default function DietDashboard({ outlets, events, base }: Props) {
  const [diet, setDiet] = useState<DietEntry[]>([]);
  const [days, setDays] = useState(30);
  useEffect(() => setDiet(readDiet()), []);
  const since = Date.now() - days * 86400000;
  const recent = useMemo(() => diet.filter((d) => d.t >= since), [diet, days]);
  const byGroup: Record<string, number> = {};
  const byOutlet: Record<string, number> = {};
  for (const d of recent) {
    const g = group(outlets[d.o]?.lean);
    byGroup[g] = (byGroup[g] || 0) + 1;
    byOutlet[d.o] = (byOutlet[d.o] || 0) + 1;
  }
  const total = recent.length;
  const missing = GROUPS.filter(([g]) => g !== "unknown" && !byGroup[g]).map(([, ko]) => ko);
  // 읽은 사건 중 한쪽 성향만 읽은 것 → 다른 쪽 기사 제안
  const suggestions = events
    .map((ev) => {
      const read = recent.filter((d) => d.e === ev.id);
      if (!read.length) return null;
      const readGroups = new Set(read.map((d) => group(outlets[d.o]?.lean)));
      const readArticles = new Set(read.map((d) => d.a));
      const options = ev.heads.filter((h) => !readArticles.has(h.article) && !readArticles.has(h.url) && !readGroups.has(group(outlets[h.outlet]?.lean)) && group(outlets[h.outlet]?.lean) !== "unknown");
      return options.length ? { ev, options: options.slice(0, 2) } : null;
    })
    .filter(Boolean) as { ev: EventHeads; options: EventHeads["heads"] }[];

  const clear = () => {
    if (!confirm("이 기기에 저장된 읽기 기록을 모두 지울까요?")) return;
    localStorage.removeItem(DIET_KEY);
    setDiet([]);
  };

  return (
    <div>
      <div style={{ display: "flex", gap: "1rem", alignItems: "center", flexWrap: "wrap" }}>
        <label style={{ display: "inline-flex", gap: "0.5rem", alignItems: "center" }}>
          기간
          <select value={days} onChange={(e) => setDays(Number((e.target as HTMLSelectElement).value))} style={{ width: "auto" }}>
            <option value={7}>최근 7일</option>
            <option value={30}>최근 30일</option>
            <option value={365}>최근 1년</option>
          </select>
        </label>
        <button class="btn ghost" type="button" onClick={clear}>기록 지우기</button>
      </div>
      {total === 0 ? (
        <div class="notice-box" style={{ marginTop: "1.5rem" }}>
          <p style={{ margin: 0 }}>아직 기록이 없습니다. 사건 화면에서 기사 원문 링크를 열면 이 기기에만 기록됩니다. 기록이 쌓이면 내가 읽은 언론의 성향 분포와 놓친 관점을 보여 드립니다.</p>
        </div>
      ) : (
        <>
          <h2 style={{ marginTop: "2rem" }}>내가 읽은 언론의 성향 분포</h2>
          <div class="lean-bar" role="img" aria-label={GROUPS.filter(([g]) => byGroup[g]).map(([g, ko]) => `${ko} ${byGroup[g]}건`).join(", ")} style={{ height: "1.1rem" }}>
            {GROUPS.map(([g]) => (byGroup[g] ? <span class={g} style={{ width: `${(100 * byGroup[g]) / total}%` }} /> : null))}
          </div>
          <div class="lean-caption">
            {GROUPS.map(([g, ko, v]) => (byGroup[g] ? <span class="lean-tag" data-v={v}>{ko} {byGroup[g]}건 ({Math.round((100 * byGroup[g]) / total)}%)</span> : null))}
          </div>
          <p class="small muted">평판 성향(정치 축) 기준입니다. 기사 하나하나의 논조와는 다를 수 있습니다.</p>
          {missing.length > 0 && <p class="notice-box warn"><strong>놓친 관점</strong>: 이 기간 동안 {missing.join("·")} 성향 언론의 기사를 열지 않았습니다.</p>}
          <h3>많이 연 언론사</h3>
          <ul class="small">
            {Object.entries(byOutlet).sort((a, b) => b[1] - a[1]).slice(0, 10).map(([o, n]) => <li><a href={`${base}outlets/${o}/`}>{outlets[o]?.name || o}</a> {n}건</li>)}
          </ul>
          {suggestions.length > 0 && (
            <>
              <h3>읽은 사건의 다른 관점</h3>
              <ul style={{ listStyle: "none", padding: 0 }}>
                {suggestions.map(({ ev, options }) => (
                  <li style={{ padding: "0.6rem 0", borderBottom: "1px solid var(--rule)" }}>
                    <a href={`${base}events/${ev.id}/`} style={{ fontWeight: 600 }}>{ev.title}</a>
                    <ul class="small">
                      {options.map((h) => <li><a href={h.url} target="_blank" rel="noopener noreferrer" data-outlet={h.outlet} data-article={h.article} data-event={ev.id} data-title={h.title}>{outlets[h.outlet]?.name || h.outlet} 「{h.title}」</a></li>)}
                    </ul>
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </div>
  );
}
