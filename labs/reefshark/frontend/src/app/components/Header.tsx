"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Sparkles, Server, Zap, Home } from "lucide-react";

const NAV = [
  { href: "/", label: "Home", icon: Home },
  { href: "/sre", label: "SRE Dashboard", icon: Server },
  { href: "/search", label: "Agentic Search", icon: Zap },
];

export default function Header() {
  const path = (usePathname() || "/").replace(/\/+$/, "") || "/";
  return (
    <header className="bg-white border-b border-slate-200 px-4 sm:px-6 py-3 flex items-center justify-between sticky top-0 z-50">
      <Link href="/" className="flex items-center gap-3">
        <div className="bg-gradient-to-br from-indigo-500 to-purple-600 rounded-xl p-2">
          <Sparkles className="w-5 h-5 text-white" />
        </div>
        <div>
          <h1 className="text-lg font-bold text-slate-900 tracking-tight">ReefShark Adventures</h1>
          <p className="text-xs text-slate-500 hidden sm:block">Navigate smarter. Dive deeper.</p>
        </div>
      </Link>
      <nav className="flex gap-2">
        {NAV.map(({ href, label, icon: Icon }) => {
          const active = href === "/" ? path === "/" : path.startsWith(href);
          return (
            <Link
              key={href}
              href={href}
              aria-current={active ? "page" : undefined}
              className={`flex items-center gap-1.5 px-3 py-2 text-sm font-semibold rounded-lg transition-all ${
                active
                  ? "text-white bg-gradient-to-r from-indigo-500 to-purple-600 shadow-sm"
                  : "text-indigo-700 bg-indigo-50 hover:bg-indigo-100"
              }`}
            >
              <Icon className="w-4 h-4" />
              {label}
            </Link>
          );
        })}
      </nav>
    </header>
  );
}
