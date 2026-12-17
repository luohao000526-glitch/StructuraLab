import type { Metadata } from "next";
import "./globals.css";
import "./first-distance-guide.css";
import "./file-actions.css";
import "./release-health.css";
import "./desktop-canvas.css";
import "./field-workbench.css";
import "./lab-workbench.css";

export const metadata: Metadata = {
  title: "StructuraLab · 结构生物学工作台",
  description: "本地优先的结构生物学科研工作台。管理项目、保存结构与序列文件。",
  icons: { icon: "data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%2048%2048%22%3E%3Crect%20width%3D%2248%22%20height%3D%2248%22%20rx%3D%2211%22%20fill%3D%22%23123d35%22/%3E%3Cg%20fill%3D%22none%22%20stroke%3D%22%23dfefda%22%20stroke-width%3D%221.8%22%20stroke-linejoin%3D%22round%22%3E%3Cpath%20d%3D%22m24%207%2015%208.5v17L24%2041%209%2032.5v-17Z%22/%3E%3Cpath%20d%3D%22m9%2015.5%2015%208.5%2015-8.5M24%2024v17M16.5%2011.2l15%208.5v17%22/%3E%3C/g%3E%3C/svg%3E" },
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="zh-CN" suppressHydrationWarning><body>{children}</body></html>;
}
