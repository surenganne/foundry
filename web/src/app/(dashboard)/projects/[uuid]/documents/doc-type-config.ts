import { ClipboardList, FileEdit, Palette, BookOpen, FileText, type LucideIcon } from "lucide-react";

export const docTypeConfig: Record<string, { labelKey: string; color: string; icon: LucideIcon }> = {
  prd: { labelKey: "documents.typePrd", color: "bg-info/12 text-info ", icon: ClipboardList },
  spec: { labelKey: "documents.typeSpec", color: "bg-success/12 text-success ", icon: FileEdit },
  design: { labelKey: "documents.typeDesign", color: "bg-review/12 text-review ", icon: Palette },
  note: { labelKey: "documents.typeNote", color: "bg-warning/12 text-warning ", icon: BookOpen },
  report: { labelKey: "documents.typeReport", color: "bg-warning/12 text-warning ", icon: FileText },
  other: { labelKey: "documents.typeOther", color: "bg-secondary text-muted-foreground ", icon: FileText },
};
