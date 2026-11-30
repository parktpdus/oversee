// 테마와 'AI 견해 접어두기' 설정. 이 기기의 localStorage에만 저장한다.
import { useEffect, useState } from "preact/hooks";

type Theme = "system" | "light" | "dark";

function applyAI(collapsed: boolean) {
  document.documentElement.dataset.aiCollapsed = collapsed ? "1" : "";
  document.querySelectorAll<HTMLDetailsElement>("details.ai-details").forEach((d) => (d.open = !collapsed));
}

export default function Settings() {
  const [theme, setTheme] = useState<Theme>("system");
  const [aiCollapsed, setAiCollapsed] = useState(false);

  useEffect(() => {
    try {
      const t = localStorage.getItem("oversee.theme");
      setTheme(t === "dark" || t === "light" ? t : "system");
      setAiCollapsed(localStorage.getItem("oversee.aiCollapsed") === "1");
    } catch {}
  }, []);

  const onTheme = (t: Theme) => {
    setTheme(t);
    try {
      if (t === "system") {
        localStorage.removeItem("oversee.theme");
        delete document.documentElement.dataset.theme;
      } else {
        localStorage.setItem("oversee.theme", t);
        document.documentElement.dataset.theme = t;
      }
    } catch {}
  };
  const onAI = (v: boolean) => {
    setAiCollapsed(v);
    try {
      localStorage.setItem("oversee.aiCollapsed", v ? "1" : "0");
    } catch {}
    applyAI(v);
  };

  return (
    <div class="settings" style={{ display: "flex", gap: "0.9rem", alignItems: "center", flexWrap: "wrap", fontSize: "var(--step--1)" }}>
      <label style={{ display: "inline-flex", gap: "0.4rem", alignItems: "center", fontWeight: 400 }}>
        <span>화면</span>
        <select value={theme} onChange={(e) => onTheme((e.target as HTMLSelectElement).value as Theme)} style={{ width: "auto", minHeight: "2.1rem", padding: "0.2em 0.5em" }} aria-label="화면 테마">
          <option value="system">시스템</option>
          <option value="light">종이(밝게)</option>
          <option value="dark">야간(어둡게)</option>
        </select>
      </label>
      <label style={{ display: "inline-flex", gap: "0.4rem", alignItems: "center", fontWeight: 400, cursor: "pointer" }}>
        <input type="checkbox" checked={aiCollapsed} onChange={(e) => onAI((e.target as HTMLInputElement).checked)} style={{ width: "1.1rem", height: "1.1rem" }} />
        <span>AI 견해 접어두기</span>
      </label>
    </div>
  );
}
