// 사건 목록 필터: 분야, 언론사, 기간, 프레이밍 기법, 검색어. 데이터는 빌드 때 페이지에 실린다(서버 없음).
import { useMemo, useState } from "preact/hooks";

export type EventRow = { id: string; title: string; ten: string; topic: string; topicKo: string; outlets: string[]; framing: string[]; date: string; controversy: number; lean: Record<string, number> };
type Props = { rows: EventRow[]; outletNames: Record<string, string>; framingNames: Record<string, string>; topics: Record<string, string>; base: string };

export default function EventFilter({ rows, outletNames, framingNames, topics, base }: Props) {
  const [q, setQ] = useState("");
  const [topic, setTopic] = useState("");
  const [outlet, setOutlet] = useState("");
  const [framing, setFraming] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const list = useMemo(
    () =>
      rows.filter(
        (r) =>
          (!q || (r.title + r.ten).includes(q)) &&
          (!topic || r.topic === topic) &&
          (!outlet || r.outlets.includes(outlet)) &&
          (!framing || r.framing.includes(framing)) &&
          (!from || r.date >= from) &&
          (!to || r.date <= to + "T99"),
      ),
    [rows, q, topic, outlet, framing, from, to],
  );
  const usedTopics = [...new Set(rows.map((r) => r.topic))];
  const usedOutlets = [...new Set(rows.flatMap((r) => r.outlets))].sort((a, b) => (outletNames[a] || a).localeCompare(outletNames[b] || b, "ko"));
  const usedFraming = [...new Set(rows.flatMap((r) => r.framing))];
  return (
    <div>
      <form role="search" onSubmit={(e) => e.preventDefault()} style={{ display: "grid", gap: "0.75rem", gridTemplateColumns: "repeat(auto-fit, minmax(11rem, 1fr))", alignItems: "end", marginBottom: "1.5rem" }}>
        <label>검색어<input type="search" value={q} onInput={(e) => setQ((e.target as HTMLInputElement).value)} placeholder="제목·요약" /></label>
        <label>분야<select value={topic} onChange={(e) => setTopic((e.target as HTMLSelectElement).value)}><option value="">전체</option>{usedTopics.map((t) => <option value={t}>{topics[t] || t}</option>)}</select></label>
        <label>언론사<select value={outlet} onChange={(e) => setOutlet((e.target as HTMLSelectElement).value)}><option value="">전체</option>{usedOutlets.map((o) => <option value={o}>{outletNames[o] || o}</option>)}</select></label>
        <label>프레이밍 기법<select value={framing} onChange={(e) => setFraming((e.target as HTMLSelectElement).value)}><option value="">전체</option>{usedFraming.map((f) => <option value={f}>{framingNames[f] || f}</option>)}</select></label>
        <label>시작일<input type="text" inputMode="numeric" placeholder="2026-11-01" value={from} onInput={(e) => setFrom((e.target as HTMLInputElement).value)} /></label>
        <label>종료일<input type="text" inputMode="numeric" placeholder="2026-11-30" value={to} onInput={(e) => setTo((e.target as HTMLInputElement).value)} /></label>
      </form>
      <p class="small muted" aria-live="polite">{list.length}개 사건</p>
      <ul class="event-list">
        {list.map((r) => (
          <li class="event-item" key={r.id}>
            <div>
              <p class="kicker" style={{ margin: "0 0 0.3rem" }}>{r.topicKo} · {r.date.slice(0, 10)}</p>
              <h3><a href={`${base}events/${r.id}/`}>{r.title}</a></h3>
              <p style={{ margin: "0.4rem 0 0" }}>{r.ten}</p>
            </div>
            <div class="small muted">
              언론사 {r.outlets.length}곳 · 논쟁도 {r.controversy.toFixed(1)}
              <br />
              {r.framing.slice(0, 4).map((f) => <span class="tag">{framingNames[f] || f}</span>)}
            </div>
          </li>
        ))}
      </ul>
      {list.length === 0 && <p>조건에 맞는 사건이 없습니다. 필터를 줄여 보세요.</p>}
    </div>
  );
}
