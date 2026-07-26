import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "BitBin Quant Trader — BTC 5min en Polymarket",
  description: "Trading cuantitativo automatizado de mercados BTC de 5 minutos en Polymarket",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className="h-full">
      <body className="h-full bg-[#292D3E] text-[#a6accd] overflow-hidden">{children}</body>
    </html>
  );
}
