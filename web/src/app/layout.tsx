import type { Metadata } from "next";
import { Plus_Jakarta_Sans, IBM_Plex_Mono } from "next/font/google";
import { LocaleProvider } from "@/contexts/locale-context";
import { ThemeProvider } from "@/components/theme-provider";
import { ProgressProvider } from "@/components/progress-provider";
import "./globals.css";

const plusJakartaSans = Plus_Jakarta_Sans({
  variable: "--font-plus-jakarta-sans",
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
});

const ibmPlexMono = IBM_Plex_Mono({
  variable: "--font-ibm-plex-mono",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
});

export const metadata: Metadata = {
  title: {
    default: "Foundry",
    template: "%s | Foundry",
  },
  description: "AI Agent & Human collaboration platform for the AI-Driven Development Lifecycle",
  openGraph: {
    title: "Foundry",
    description: "AI Agent & Human collaboration platform for the AI-Driven Development Lifecycle",
    type: "website",
    siteName: "Foundry",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    // suppressHydrationWarning: next-themes' pre-hydration script mutates the
    // <html> class before React hydrates, which would otherwise trip a
    // hydration mismatch on the class attribute. This suppresses that one
    // expected diff (it does not silence real mismatches on descendants).
    <html lang="en" suppressHydrationWarning>
      <body
        className={`${plusJakartaSans.variable} ${ibmPlexMono.variable} antialiased`}
      >
        <ThemeProvider>
          {/*
            ProgressProvider (top-of-page navigation loading bar) is mounted
            inside ThemeProvider so its `hsl(var(--primary))` color resolves to
            the active theme's primary — see progress-provider.tsx.
          */}
          <ProgressProvider>
            <LocaleProvider>{children}</LocaleProvider>
          </ProgressProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
