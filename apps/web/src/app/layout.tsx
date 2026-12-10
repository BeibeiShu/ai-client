import type { Metadata, Viewport } from "next";
import { DevToolsPosition } from "@/components/devtools-position";
import { ThemeSync } from "@/components/theme";
import { themeBootstrap } from "@/lib/theme";
import "./globals.css";
import "katex/dist/katex.min.css";
import "highlight.js/styles/github.css";


export const metadata: Metadata = {
  title: "AI Client",
  icons: { apple: { url: "/icons/apple-touch-icon.png", sizes: "180x180" } },
};

export const viewport: Viewport = {
  viewportFit: "cover",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#ffffff" },
    { media: "(prefers-color-scheme: dark)", color: "#0a0a0a" },
  ],
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" className="font-sans" suppressHydrationWarning>
      <head><script dangerouslySetInnerHTML={{ __html: themeBootstrap }} /></head>
      <body className="antialiased">
        {process.env.NODE_ENV === "development" && <DevToolsPosition />}
        <ThemeSync />
        {children}
      </body>
    </html>
  );
}
