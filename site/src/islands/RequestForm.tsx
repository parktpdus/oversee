// 분석 요청: 정적 사이트라 직접 처리하지 않는다. GitHub 이슈(미리 채운 양식) 또는 data/queue.json 편집 화면으로 연결한다.
import { useState } from "preact/hooks";

export default function RequestForm({ repo }: { repo: string }) {
  const [url, setUrl] = useState("");
  const [note, setNote] = useState("");
  let valid = false;
  let host = "";
  try {
    const u = new URL(url);
    valid = /^https?:$/.test(u.protocol) && !!u.hostname;
    host = u.hostname;
  } catch {}
  const portal = /(^|\.)(naver\.com|daum\.net|kakao\.com)$/.test(host);
  const body = `분석을 요청할 기사 URL:\n${url}\n\n메모(선택):\n${note || "-"}\n\n---\n이 이슈는 다음 정기 실행 때 data/queue.json으로 옮겨져 처리됩니다.`;
  const issueHref = `https://github.com/${repo}/issues/new?title=${encodeURIComponent(`분석 요청: ${host || "URL"}`)}&labels=analysis-request&body=${encodeURIComponent(body)}`;
  const editHref = `https://github.com/${repo}/edit/main/data/queue.json`;
  return (
    <form onSubmit={(e) => e.preventDefault()} style={{ display: "grid", gap: "0.9rem", maxWidth: "42rem" }}>
      <label>
        기사 URL
        <input type="url" required value={url} placeholder="https://www.example.co.kr/article/…" onInput={(e) => setUrl((e.target as HTMLInputElement).value.trim())} aria-describedby="url-help" />
      </label>
      <p id="url-help" class="small muted" style={{ margin: 0 }}>언론사 기사 원문 주소를 넣어 주세요. 포털(네이버·다음) 뉴스 주소는 약관 문제로 처리하지 않으니, 원문 링크를 넣어 주세요.</p>
      {portal && <p class="notice-box warn small" style={{ margin: 0 }}>포털 주소입니다. 기사 화면의 '원문 보기' 링크를 넣어 주세요.</p>}
      <label>
        메모(선택)
        <textarea rows={3} value={note} onInput={(e) => setNote((e.target as HTMLTextAreaElement).value)} placeholder="궁금한 점, 비교해 보고 싶은 언론사 등" />
      </label>
      <div style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap" }}>
        <a class="btn" href={valid && !portal ? issueHref : undefined} aria-disabled={!valid || portal} target="_blank" rel="noopener noreferrer" style={!valid || portal ? { opacity: 0.5, pointerEvents: "none" } : {}}>
          GitHub 이슈로 요청하기
        </a>
        <a class="btn ghost" href={editHref} target="_blank" rel="noopener noreferrer">queue.json 직접 편집</a>
      </div>
      <p class="small muted" style={{ margin: 0 }}>
        직접 편집할 때는 <code>"requests"</code> 배열 끝에 <code>{`{"url": "${url || "https://…"}"}`}</code>를 추가하고 커밋하면 됩니다. 다음 정기 실행 때 처리됩니다.
      </p>
    </form>
  );
}
