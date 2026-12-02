import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import { Suspense, type ReactNode } from "react";
import { AppShell } from "@/components/layout/AppShell";
import { Providers } from "@/components/layout/Providers";
import "./globals.css";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: "Quantour — Competitive Intelligence & Financial Analytics",
  description:
    "Auditable, scope-isolated multi-industry competitive intelligence across Indian Banking and Telecom backed by read-only DuckDB and primary filing provenance.",
};

function ShellFallback() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-[#F6F8FA] text-xs text-[#475569]">
      Loading Quantour research workspace…
    </div>
  );
}

export default function RootLayout({
  children,
}: Readonly<{
  children: ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${inter.variable} ${jetbrainsMono.variable}`}
    >
      <body className="min-h-screen bg-[#F6F8FA] font-sans text-[#0F172A] antialiased">
        <Suspense fallback={<ShellFallback />}>
          <Providers>
            <AppShell>{children}</AppShell>
          </Providers>
        </Suspense>
      </body>
    </html>
  );
}
