import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "ReconLedger AI | Autonomous Financial Close & 3-Way Match Control Tower",
  description:
    "Bounded-autonomy three-way Invoice-PO-GRN reconciliation with deterministic Decimal MCP tools, PageIndex MSA tree navigation, and SOX Maker-Checker governance.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${geistSans.variable} ${geistMono.variable} dark`}>
      <body className="min-h-[100dvh] bg-[#0b0d10] text-[#f3f5f8] antialiased selection:bg-[#ff5a1f]/30 selection:text-white">
        {children}
      </body>
    </html>
  );
}
