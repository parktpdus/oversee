// '내 뉴스 식단' 기록: 앱에서 연 기사 링크(data-outlet)를 이 기기의 localStorage에만 남긴다. 서버로 보내지 않는다.
import { useEffect } from "preact/hooks";

export const DIET_KEY = "oversee.diet";
export type DietEntry = { o: string; a: string; e?: string; t: number; title?: string };

export function readDiet(): DietEntry[] {
  try {
    return JSON.parse(localStorage.getItem(DIET_KEY) || "[]");
  } catch {
    return [];
  }
}

export default function DietRecorder() {
  useEffect(() => {
    const onClick = (ev: MouseEvent) => {
      const a = (ev.target as HTMLElement)?.closest?.("a[data-outlet]") as HTMLAnchorElement | null;
      if (!a) return;
      const entry: DietEntry = { o: a.dataset.outlet!, a: a.dataset.article || a.href, e: a.dataset.event, t: Date.now(), title: a.dataset.title };
      try {
        const list = readDiet().filter((x) => x.a !== entry.a);
        list.push(entry);
        localStorage.setItem(DIET_KEY, JSON.stringify(list.slice(-500)));
      } catch {}
    };
    document.addEventListener("click", onClick, true);
    document.addEventListener("auxclick", onClick, true);
    return () => {
      document.removeEventListener("click", onClick, true);
      document.removeEventListener("auxclick", onClick, true);
    };
  }, []);
  return null;
}
