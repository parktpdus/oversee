// 스키마 열거값 → 한국어 표시 문구. 색만으로 정보를 전달하지 않도록 모든 상태에 텍스트를 붙인다.

export const SENTENCE: Record<string, { ko: string; short: string; desc: string }> = {
  fact: { ko: "사실", short: "F", desc: "기자가 단정하는, 검증 가능한 진술" },
  claim: { ko: "주장", short: "C", desc: "출처가 있는 주장·발언·전언" },
  interpretation: { ko: "해석", short: "I", desc: "기자의 해석·평가·전망·인과 추론" },
  opinion: { ko: "의견", short: "O", desc: "당위·처방·가치판단의 직접 주장" },
};
export const LABEL_LETTER: Record<string, string> = { F: "fact", C: "claim", I: "interpretation", O: "opinion" };

export const FACT_STATUS: Record<string, { ko: string; desc: string }> = {
  confirmed: { ko: "확인됨", desc: "1차 자료로 직접 확인했거나 서로 다른 출처 2곳 이상이 전함" },
  disputed: { ko: "엇갈림", desc: "출처끼리 내용이 다름" },
  unverified: { ko: "확인 안 됨", desc: "출처가 하나뿐" },
};
export const FACT_KIND: Record<string, string> = { event: "사건", statement: "발언", number: "수치", legal: "법·절차", background: "배경" };
export const MATERIALITY: Record<string, string> = { core: "핵심", supporting: "보조", context: "배경" };

export const COVERAGE: Record<string, { ko: string; sym: string }> = {
  reported: { ko: "보도함", sym: "●" },
  different: { ko: "다르게 보도", sym: "◐" },
  omitted: { ko: "다루지 않음", sym: "✕" },
  not_yet: { ko: "보도 뒤에 확인된 사실", sym: "…" },
};

export const HEADLINE: Record<string, { ko: string; desc: string }> = {
  consistent: { ko: "본문과 일치", desc: "제목이 본문을 정확히 요약" },
  stronger: { ko: "본문보다 강함", desc: "본문이 지지하는 것보다 단정적·자극적" },
  weaker: { ko: "본문보다 약함", desc: "본문의 핵심을 제목이 흐림" },
  different: { ko: "본문과 다른 인상", desc: "본문의 부차적 내용으로 핵심을 바꿈" },
  quote_shield: { ko: "따옴표 속 주장을 제목에", desc: "검증 없는 자극적 주장을 따옴표로 제목에 올림" },
};

export const FRAMING: Record<string, { ko: string; desc: string }> = {
  value_laden_language: { ko: "가치 판단 어휘", desc: "같은 행위를 평가가 실린 말로 부름 (예: 개혁/강행)" },
  agent_deletion: { ko: "행위자 삭제·수동태", desc: "누가 했는지 지우거나 흐림 (예: '논란이 일고 있다')" },
  quote_shield: { ko: "따옴표 뒤에 숨기", desc: "검증되지 않은 주장을 인용 형식으로 앞세움" },
  selective_quotation: { ko: "선택적 인용", desc: "발언·문서의 일부만 따서 뜻을 바꿈" },
  anonymous_reliance: { ko: "익명 출처 의존", desc: "핵심 주장이 익명 출처에만 기댐" },
  false_balance: { ko: "거짓 균형", desc: "근거 수준이 다른 주장을 동등하게 놓음" },
  context_omission: { ko: "맥락 삭제", desc: "해석을 바꿀 배경·조건을 뺌" },
  numeric_framing: { ko: "숫자 프레이밍", desc: "기준점 골라잡기, 절대값↔비율 바꿔치기" },
  association: { ko: "연관 짓기", desc: "관련이 확인되지 않은 대상과 나란히 놓음" },
  emotional_appeal: { ko: "감정 호소", desc: "필요 이상의 감정 자극" },
  causal_leap: { ko: "인과 비약", desc: "선후·상관을 인과로 단정" },
  hasty_generalization: { ko: "성급한 일반화", desc: "소수 사례로 전체를 단정" },
};

export const PRIMARY_TYPE: Record<string, string> = {
  press_release: "보도자료",
  court_ruling: "판결문",
  constitutional_court: "헌법재판소 결정",
  assembly_record: "국회 회의록",
  bill: "의안",
  disclosure: "공시",
  statistics: "통계",
  paper: "논문·보고서",
  election: "선거 자료",
  official_statement: "공식 성명·논평",
  law: "법령",
  foreign_official: "외국 정부·국제기구",
  other: "기타",
};
export const PRIMARY_STATUS: Record<string, string> = { retrieved: "원문 확인", not_found: "원문 찾지 못함", inaccessible: "접근 불가" };
export const COMPARISON: Record<string, string> = {
  consistent: "일치",
  abridged: "축약",
  exaggerated: "과장",
  context_removed: "맥락 삭제",
  numbers_differ: "수치 상이",
  misattributed: "발언 주체 상이",
  unsupported: "원문에 근거 없음",
};

export const GENRE: Record<string, string> = {
  straight: "스트레이트",
  analysis: "분석",
  feature: "기획",
  interview: "인터뷰",
  editorial: "사설",
  column: "칼럼",
  wire_rewrite: "통신 기사 전재",
};

export const TOPIC: Record<string, string> = {
  politics: "정치",
  economy: "경제",
  north_korea_diplomacy: "대북·외교",
  labor_business: "노동·기업",
  law_justice: "법·사법",
  society: "사회",
  international: "국제",
  tech_science: "기술·과학",
  environment_energy: "환경·에너지",
  health_welfare: "보건·복지",
  education: "교육",
  culture_media: "문화·미디어",
  disaster_safety: "재난·안전",
};

export const AXES: Record<string, { ko: string; neg: string; pos: string }> = {
  politics: { ko: "정치", neg: "진보", pos: "보수" },
  economy: { ko: "경제", neg: "분배·규제", pos: "시장·성장" },
  north_korea: { ko: "대북·외교", neg: "대화", pos: "압박" },
  labor: { ko: "노동·기업", neg: "노동 친화", pos: "기업 친화" },
  government: { ko: "현 정부와의 관계", neg: "비판적", pos: "우호적" },
};

export const ALIGN: Record<string, string> = {
  aligned: "평소 성향과 일치",
  deviates: "평소 성향에서 이탈",
  neutral: "중립적 처리",
  off_center: "중도 매체의 한쪽 처리",
  no_reputation: "평판 성향 정보 없음",
};

export const LEAN_GROUP: Record<string, string> = { progressive: "진보", center: "중도", conservative: "보수", unknown: "성향 정보 없음" };

export const CONFIDENCE_KO: Record<string, string> = { low: "낮음", medium: "중간", high: "높음" };

export const TEXT_ACCESS: Record<string, string> = {
  full: "본문 분석",
  metadata_only: "제목·시각만(본문 접근 거부)",
  none: "수집 안 함",
};

export const SOURCE_TYPE: Record<string, string> = {
  government: "정부",
  presidential_office: "대통령실",
  ruling_party: "여당",
  opposition_party: "야당",
  other_party: "기타 정당",
  prosecution_police: "검찰·경찰",
  court: "법원",
  business: "기업",
  business_group: "경제단체",
  labor: "노동계",
  civic: "시민단체",
  expert: "전문가",
  citizen: "시민",
  foreign_government: "외국 정부",
  international_org: "국제기구",
  media: "언론",
  document: "문서",
  other: "기타",
};

export function leanWord(v: number | null | undefined): string {
  if (v === null || v === undefined) return "성향 정보 없음";
  return { "-2": "진보", "-1": "진보 경향", "0": "중도", "1": "보수 경향", "2": "보수" }[String(v)] || "성향 정보 없음";
}

export function axisWord(axis: string, v: number | null | undefined): string {
  const a = AXES[axis];
  if (!a || v === null || v === undefined) return "평가 보류";
  if (v === 0) return "중간";
  return `${Math.abs(v) === 2 ? "" : "다소 "}${v < 0 ? a.neg : a.pos}`.trim();
}

export function controversyWord(s: number): string {
  return s >= 0.7 ? "높음" : s >= 0.4 ? "중간" : "낮음";
}

export function fmtDate(iso?: string | null, withTime = true): string {
  if (!iso) return "";
  const d = new Date(iso);
  const kst = new Date(d.getTime() + (9 * 60 + d.getTimezoneOffset()) * 60000);
  const p = (n: number) => String(n).padStart(2, "0");
  const date = `${kst.getFullYear()}.${p(kst.getMonth() + 1)}.${p(kst.getDate())}`;
  return withTime && iso.length > 10 ? `${date} ${p(kst.getHours())}:${p(kst.getMinutes())}` : date;
}

export function pct(x: number | null | undefined, digits = 0): string {
  return x === null || x === undefined ? "—" : `${(x * 100).toFixed(digits)}%`;
}
