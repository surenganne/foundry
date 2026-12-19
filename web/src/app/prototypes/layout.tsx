/** Isolated prototype surface — not linked from production nav. */
export default function PrototypesLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <div className="min-h-screen bg-background font-sans text-foreground antialiased">
      {children}
    </div>
  );
}
