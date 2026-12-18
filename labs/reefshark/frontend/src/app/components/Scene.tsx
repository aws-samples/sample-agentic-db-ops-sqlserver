// Drawn travel scenes for cards and the Home banner. Plain SVG, no image files,
// so the sample ships without third-party photos and works offline.
import type { ReactNode } from "react";

export type SceneKind =
  | "beach" | "island" | "city" | "mountain" | "snow" | "aurora"
  | "safari" | "desert" | "temple" | "flight" | "hotel" | "road" | "activity";

const RULES: [RegExp, SceneKind][] = [
  [/zermatt|ski|snow|alps|winter sport/i, "snow"],
  [/reykjav|iceland|northern lights|aurora|penguin|antarctic/i, "aurora"],
  [/serengeti|safari|savanna|wildlife|cape town/i, "safari"],
  [/marrakech|desert|dune|dubai|sahara/i, "desert"],
  [/kyoto|temple|chiang mai|angkor|shrine/i, "temple"],
  [/santorini|dubrovnik|greek island|cyclad/i, "island"],
  [/banff|queenstown|machu picchu|mountain|lake|canoe|hik|trek|national park|alpine/i, "mountain"],
  [/barcelona|lisbon|paris|rome|tokyo|london|new york|city|museum|old town/i, "city"],
  [/mallorca|crete|bali|algarve|beach|coast|surf|island|tropical|sea|shallow water|snorkel/i, "beach"],
];

export function sceneFor(...text: (string | null | undefined)[]): SceneKind {
  const s = text.filter(Boolean).join(" ");
  for (const [re, kind] of RULES) if (re.test(s)) return kind;
  return "beach";
}

function hash(s: string): number {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return h;
}

// Theme colors (Atlas indigo, purple, amber)
const SKY: Record<SceneKind, [string, string]> = {
  beach: ["#7dd3fc", "#e0f2fe"], island: ["#60a5fa", "#e0f2fe"], city: ["#a5b4fc", "#fde68a"],
  mountain: ["#93c5fd", "#e0e7ff"], snow: ["#bfdbfe", "#f8fafc"], aurora: ["#1e1b4b", "#312e81"],
  safari: ["#fdba74", "#fef3c7"], desert: ["#fb923c", "#fde68a"], temple: ["#f9a8d4", "#fef3c7"],
  flight: ["#818cf8", "#e0e7ff"], hotel: ["#c4b5fd", "#fef3c7"], road: ["#93c5fd", "#fef9c3"],
  activity: ["#a5b4fc", "#ecfeff"],
};

function layers(kind: SceneKind, h: number): ReactNode {
  const sx = 60 + (h % 260), sy = 38 + (h % 30);
  const sun = <circle cx={sx} cy={sy} r={kind === "aurora" ? 14 : 22} fill={kind === "aurora" ? "#e0e7ff" : "#FDB813"} opacity={kind === "aurora" ? 0.9 : 0.95} />;
  switch (kind) {
    case "beach":
      return <>{sun}
        <path d="M0 120 Q100 108 200 118 T400 114 V200 H0Z" fill="#0ea5e9" />
        <path d="M0 132 Q100 122 200 132 T400 128" stroke="#e0f2fe" strokeWidth="3" fill="none" opacity=".7" />
        <path d="M0 158 Q120 140 240 152 T400 146 V200 H0Z" fill="#fde68a" />
        <path d="M318 160 q8-50 -6-86" stroke="#92400e" strokeWidth="6" fill="none" strokeLinecap="round" />
        <path d="M312 76 q-30-6 -44 12 M312 76 q-10-22 -34-22 M312 76 q20-20 44-10 M312 76 q30 2 38 24 M312 76 q4-24 -6-36" stroke="#16a34a" strokeWidth="7" fill="none" strokeLinecap="round" />
      </>;
    case "island":
      return <>{sun}
        <path d="M0 128 H400 V200 H0Z" fill="#2563eb" />
        <path d="M40 130 Q140 60 260 96 Q330 110 380 130Z" fill="#a8a29e" />
        {[90, 120, 150, 180, 210, 240].map((x, i) => <rect key={x} x={x} y={100 - (i % 3) * 8} width="22" height="18" rx="2" fill="#fff" />)}
        <path d="M168 84 a10 10 0 0 1 20 0Z" fill="#3b82f6" /><rect x="168" y="84" width="20" height="12" fill="#fff" />
        <path d="M0 150 Q100 142 200 150 T400 146" stroke="#bfdbfe" strokeWidth="2" fill="none" opacity=".6" />
      </>;
    case "city":
      return <>{sun}
        {[[0, 90, 50], [46, 70, 40], [82, 100, 54], [132, 58, 36], [164, 84, 60], [220, 66, 34], [250, 96, 56], [302, 74, 44], [342, 92, 58]].map(([x, y, w], i) =>
          <g key={i}><rect x={x} y={y} width={w} height={200 - y} fill={i % 2 ? "#6366f1" : "#4f46e5"} />
            {Array.from({ length: 5 }).map((_, r) => <rect key={r} x={x + 8} y={y + 12 + r * 18} width={w - 16} height="5" fill="#fde68a" opacity=".55" />)}</g>)}
        <path d="M148 58 L150 30 L152 58" stroke="#4338ca" strokeWidth="3" />
        <rect x="0" y="176" width="400" height="24" fill="#334155" />
      </>;
    case "mountain":
      return <>{sun}
        <path d="M0 140 L70 70 L130 120 L200 50 L280 118 L340 76 L400 124 V200 H0Z" fill="#6366f1" />
        <path d="M200 50 L220 68 L208 66 L196 74 L184 64Z M70 70 L84 84 L72 82 L62 88Z" fill="#fff" />
        <path d="M0 150 L90 108 L170 146 L260 100 L400 150 V200 H0Z" fill="#15803d" />
        <path d="M0 168 Q200 156 400 168 V200 H0Z" fill="#38bdf8" />
        <path d="M150 172 q30 -8 60 0" stroke="#92400e" strokeWidth="4" fill="none" strokeLinecap="round" />
      </>;
    case "snow":
      return <>{sun}
        <path d="M0 150 L80 80 L140 120 L220 30 L300 110 L360 70 L400 100 V200 H0Z" fill="#818cf8" />
        <path d="M220 30 L256 66 L236 60 L220 74 L204 60 L186 66Z M80 80 L104 102 L86 98 L70 104 L60 98Z M360 70 L380 88 L362 86Z" fill="#fff" />
        <path d="M0 160 Q200 130 400 160 V200 H0Z" fill="#f1f5f9" />
        {[40, 70, 330, 360].map(x => <path key={x} d={`M${x} 172 l10 -28 l10 28Z`} fill="#166534" />)}
      </>;
    case "aurora":
      return <>{sun}
        {Array.from({ length: 22 }).map((_, i) => <circle key={i} cx={(h >> (i % 8)) % 400} cy={(i * 37) % 90} r="1.2" fill="#fff" opacity=".8" />)}
        <path d="M0 80 Q100 20 200 70 T400 40" stroke="#34d399" strokeWidth="18" fill="none" opacity=".55" />
        <path d="M0 100 Q120 50 220 90 T400 66" stroke="#a78bfa" strokeWidth="12" fill="none" opacity=".45" />
        <path d="M0 150 L90 110 L160 140 L250 100 L400 146 V200 H0Z" fill="#1e293b" />
        <path d="M0 170 Q200 160 400 170 V200 H0Z" fill="#e2e8f0" />
      </>;
    case "safari":
      return <>{sun}
        <path d="M0 140 Q200 128 400 140 V200 H0Z" fill="#d97706" />
        <path d="M0 160 Q200 150 400 162 V200 H0Z" fill="#b45309" />
        <path d="M110 140 V104 M110 104 q-40 -4 -54 6 q30 -20 54 -10 q30 -12 56 8 q-20 -8 -56 -4" stroke="#422006" strokeWidth="5" fill="#422006" />
        <ellipse cx="110" cy="100" rx="52" ry="10" fill="#3f6212" />
        <g fill="#422006"><rect x="260" y="128" width="36" height="14" rx="6" /><rect x="292" y="104" width="5" height="28" /><rect x="288" y="98" width="12" height="8" rx="3" />
          <rect x="264" y="140" width="4" height="14" /><rect x="288" y="140" width="4" height="14" /></g>
      </>;
    case "desert":
      return <>{sun}
        <path d="M0 140 Q100 100 200 136 T400 120 V200 H0Z" fill="#f59e0b" />
        <path d="M0 166 Q140 136 260 162 T400 150 V200 H0Z" fill="#d97706" />
        <g fill="#7c2d12"><rect x="300" y="96" width="40" height="44" /><path d="M300 96 a20 20 0 0 1 40 0Z" /><rect x="346" y="70" width="10" height="70" /></g>
        <path d="M80 150 v-24 M80 132 h-10 v-8 M80 138 h10 v-10" stroke="#166534" strokeWidth="5" fill="none" strokeLinecap="round" />
      </>;
    case "temple":
      return <>{sun}
        <path d="M0 150 Q200 136 400 150 V200 H0Z" fill="#65a30d" />
        <g fill="#b91c1c"><rect x="150" y="70" width="100" height="10" rx="2" /><rect x="140" y="62" width="120" height="8" rx="4" />
          <rect x="164" y="80" width="10" height="72" /><rect x="226" y="80" width="10" height="72" /><rect x="158" y="96" width="84" height="7" /></g>
        <path d="M300 150 l20 -50 l20 50Z M60 150 l16 -40 l16 40Z" fill="#f9a8d4" opacity=".8" />
      </>;
    case "flight":
      return <>{sun}
        <ellipse cx="90" cy="130" rx="60" ry="16" fill="#fff" opacity=".9" /><ellipse cx="320" cy="150" rx="80" ry="18" fill="#fff" opacity=".9" />
        <path d="M150 104 L300 84 Q318 82 318 90 Q318 96 300 98 L150 112Z" fill="#fff" stroke="#4f46e5" strokeWidth="2" />
        <path d="M232 92 L198 58 L214 58 L262 90Z M232 102 L210 130 L224 130 L258 100Z M156 106 L140 84 L150 84 L170 104Z" fill="#6366f1" />
        <path d="M60 110 Q110 104 150 108" stroke="#fff" strokeWidth="3" strokeDasharray="6 6" fill="none" />
      </>;
    case "hotel":
      return <>{sun}
        <rect x="120" y="50" width="160" height="150" rx="4" fill="#6366f1" />
        {Array.from({ length: 5 }).map((_, r) => Array.from({ length: 5 }).map((_, c) =>
          <rect key={`${r}${c}`} x={134 + c * 28} y={64 + r * 24} width="18" height="12" rx="2" fill="#fde68a" opacity={(r + c + h) % 3 ? 0.85 : 0.35} />))}
        <rect x="186" y="176" width="28" height="24" fill="#312e81" />
        <path d="M60 200 q6-60 -4-96 M330 200 q-6-60 4-96" stroke="#92400e" strokeWidth="5" fill="none" />
        <path d="M56 104 q-24 0 -32 14 M56 104 q16-16 36-8 M334 104 q24 0 32 14 M334 104 q-16-16 -36-8" stroke="#16a34a" strokeWidth="6" fill="none" strokeLinecap="round" />
      </>;
    case "road":
      return <>{sun}
        <path d="M0 130 L120 90 L220 120 L320 84 L400 110 V200 H0Z" fill="#86efac" />
        <path d="M150 200 L196 120 H212 L270 200Z" fill="#475569" />
        <path d="M204 126 V140 M204 152 V170 M204 182 V200" stroke="#fde68a" strokeWidth="3" />
        <g><rect x="214" y="160" width="46" height="18" rx="6" fill="#FDB813" /><rect x="222" y="150" width="28" height="14" rx="5" fill="#fbbf24" />
          <circle cx="224" cy="180" r="6" fill="#1e293b" /><circle cx="250" cy="180" r="6" fill="#1e293b" /></g>
      </>;
    default:
      return <>{sun}
        <path d="M0 140 Q100 110 200 140 T400 130 V200 H0Z" fill="#22c55e" />
        <path d="M0 166 Q200 150 400 166 V200 H0Z" fill="#16a34a" />
        <circle cx="300" cy="120" r="18" fill="#f472b6" /><path d="M300 138 v30" stroke="#a16207" strokeWidth="4" />
      </>;
  }
}

export default function Scene({ kind, seed = "", className = "", children }:
  { kind: SceneKind; seed?: string; className?: string; children?: ReactNode }) {
  const h = hash(seed + kind);
  const [top, bottom] = SKY[kind];
  const id = `sky-${kind}-${h % 9973}`;
  return (
    <div className={`relative overflow-hidden shrink-0 aspect-[2/1] ${className}`}>
      <svg viewBox="0 0 400 200" preserveAspectRatio="xMidYMid slice" className="absolute inset-0 w-full h-full" aria-hidden="true">
        <defs><linearGradient id={id} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={top} /><stop offset="1" stopColor={bottom} /></linearGradient></defs>
        <rect width="400" height="200" fill={`url(#${id})`} />
        {layers(kind, h)}
      </svg>
      {children && <div className="relative h-full">{children}</div>}
    </div>
  );
}
