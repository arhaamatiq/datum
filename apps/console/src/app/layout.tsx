import type { Metadata } from "next";
import "./globals.css";
import StoreProvider from "@/store/StoreProvider";
import AppShell from "@/components/AppShell";

export const metadata: Metadata = {
  title: "Datum — Parametric CAD Engineering Review Console",
  description:
    "Engineering change review console with 3D B-Rep revision diffing, PostgreSQL recursive impact graphs, AgentGate hash-chained audits, and atomic revision commits.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark">
      <body className="antialiased">
        <StoreProvider>
          <AppShell>{children}</AppShell>
        </StoreProvider>
      </body>
    </html>
  );
}
