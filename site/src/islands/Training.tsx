// 훈련 모드: 분석된 기사의 문장으로 사실/주장/해석/의견 가리기, 프레이밍 기법 찾기. 점수는 이 기기에만 저장.
import { useEffect, useMemo, useState } from "preact/hooks";

export type SentenceItem = { id: string; text: string; label: "fact" | "claim" | "interpretation" | "opinion"; reason?: string; source: string; href?: string };
export type FramingItem = { id: string; text: string; kind: "quote" | "headline"; techniques: string[]; explanation: string; source: string; href?: string };
type Props = { sentences: SentenceItem[]; framing: FramingItem[]; framingNames: Record<string, { ko: string; desc: string }>; labelNames: Record<string, { ko: string; desc: string }> };

const KEY = "oversee.training";
type Score = { s: { right: number; total: number }; f: { right: number; total: number }; seen: string[] };
const empty: Score = { s: { right: 0, total: 0 }, f: { right: 0, total: 0 }, seen: [] };

function shuffle<T>(arr: T[], seed: number): T[] {
  const a = arr.slice();
  let x = seed || 1;
  for (let i = a.length - 1; i > 0; i--) {
    x = (x * 1103515245 + 12345) % 2147483648;
    const j = x % (i + 1);
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

export default function Training({ sentences, framing, framingNames, labelNames }: Props) {
  const [mode, setMode] = useState<"s" | "f">("s");
  const [score, setScore] = useState<Score>(empty);
  const [seed, setSeed] = useState(1);
  const [idx, setIdx] = useState(0);
  const [answer, setAnswer] = useState<string | null>(null);
  useEffect(() => {
    try {
      setScore({ ...empty, ...JSON.parse(localStorage.getItem(KEY) || "{}") });
    } catch {}
    setSeed(Math.floor(Math.random() * 1e6) + 1);
  }, []);
  const pool = useMemo(() => shuffle(mode === "s" ? sentences : framing, seed), [mode, seed, sentences, framing]);
  const item = pool.length ? pool[idx % pool.length] : null;
  const options = useMemo(() => {
    if (!item || mode === "s") return Object.keys(labelNames);
    const f = item as FramingItem;
    const others = shuffle(Object.keys(framingNames).filter((k) => !f.techniques.includes(k)), seed + idx).slice(0, 3);
    return shuffle([f.techniques[0], ...others], seed + idx * 7);
  }, [item, mode, seed, idx]);

  const save = (s: Score) => {
    setScore(s);
    try {
      localStorage.setItem(KEY, JSON.stringify({ ...s, seen: s.seen.slice(-500) }));
    } catch {}
  };
  const choose = (opt: string) => {
    if (!item || answer) return;
    setAnswer(opt);
    const right = mode === "s" ? opt === (item as SentenceItem).label : (item as FramingItem).techniques.includes(opt);
    const k = mode;
    save({ ...score, [k]: { right: score[k].right + (right ? 1 : 0), total: score[k].total + 1 }, seen: [...score.seen, item.id] });
  };
  const next = () => {
    setAnswer(null);
    setIdx(idx + 1);
  };
  const reset = () => save(empty);
  const sc = score[mode];

  if (!sentences.length && !framing.length) return <p class="notice-box">아직 훈련에 쓸 분석 문장이 없습니다. 사건이 게시되면 그 기사들의 인용 문장으로 문제가 만들어집니다.</p>;
  return (
    <div>
      <div role="tablist" aria-label="훈련 종류" style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", marginBottom: "1rem" }}>
        <button role="tab" aria-selected={mode === "s"} class={mode === "s" ? "btn" : "btn ghost"} onClick={() => { setMode("s"); setIdx(0); setAnswer(null); }} disabled={!sentences.length}>사실·주장·해석·의견 가리기 ({sentences.length})</button>
        <button role="tab" aria-selected={mode === "f"} class={mode === "f" ? "btn" : "btn ghost"} onClick={() => { setMode("f"); setIdx(0); setAnswer(null); }} disabled={!framing.length}>프레이밍 기법 찾기 ({framing.length})</button>
      </div>
      <p class="small" aria-live="polite">
        점수 <span class="stat-inline">{sc.right}</span> / {sc.total}
        {sc.total > 0 && ` (${Math.round((100 * sc.right) / sc.total)}%)`} · <button type="button" class="btn ghost" style={{ minHeight: "1.8rem", padding: "0.1em 0.6em" }} onClick={reset}>점수 초기화</button>
      </p>
      {item && (
        <div style={{ borderTop: "2px solid var(--ink)", paddingTop: "1rem" }}>
          <p class="kicker" style={{ margin: 0 }}>{mode === "s" ? "이 문장은 무엇일까요?" : (item as FramingItem).kind === "headline" ? "이 제목에서 보이는 프레이밍 기법은?" : "이 문장에서 보이는 프레이밍 기법은?"}</p>
          <blockquote style={{ fontFamily: "var(--font-display)", fontSize: "var(--step-1)", margin: "0.5rem 0 1rem", lineHeight: 1.6 }}>“{item.text}”</blockquote>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            {options.map((o) => {
              const label = mode === "s" ? labelNames[o]?.ko : framingNames[o]?.ko;
              const isRight = mode === "s" ? o === (item as SentenceItem).label : (item as FramingItem).techniques.includes(o);
              const style = answer ? (isRight ? { borderColor: "var(--ok)", color: "var(--ok)" } : o === answer ? { borderColor: "var(--mark)", color: "var(--mark)" } : {}) : {};
              return (
                <button type="button" class="btn ghost" style={style} onClick={() => choose(o)} disabled={!!answer && o !== answer && !isRight} aria-pressed={answer === o}>
                  {label}{answer && isRight ? " ✓" : answer === o ? " ✕" : ""}
                </button>
              );
            })}
          </div>
          {answer && (
            <div class="ai-memo" style={{ marginTop: "1.5rem", paddingBlock: "1rem" }}>
              <p class="small" style={{ margin: "0 0 0.5rem" }}><strong>AI 분석과 비교</strong> — AI의 판정도 틀릴 수 있습니다.</p>
              {mode === "s" ? (
                <p style={{ margin: 0 }}>AI 판정: <strong>{labelNames[(item as SentenceItem).label].ko}</strong> — {labelNames[(item as SentenceItem).label].desc}{(item as SentenceItem).reason && `. ${(item as SentenceItem).reason}`}</p>
              ) : (
                <p style={{ margin: 0 }}>AI 판정: <strong>{(item as FramingItem).techniques.map((t) => framingNames[t]?.ko).join(", ")}</strong> — {(item as FramingItem).explanation}</p>
              )}
              <p class="small muted" style={{ margin: "0.5rem 0 0" }}>출처: {item.href ? <a href={item.href}>{item.source}</a> : item.source}</p>
            </div>
          )}
          {answer && <button type="button" class="btn" style={{ marginTop: "1rem" }} onClick={next}>다음 문제</button>}
        </div>
      )}
    </div>
  );
}
