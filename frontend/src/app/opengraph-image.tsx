import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { ImageResponse } from "next/og";

// The link-preview card (LinkedIn, Slack, X, email). Rendered once at build time.
// Hex, not var(--token): this is a PNG, drawn outside the page and its themes. The
// values are the landing's --lp-dark, --lp-accent and --lp-dark-muted (globals.css).
export const alt = "Kairos: the plant already knows. Nobody can find it in time.";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default async function OpenGraphImage() {
  const logo = await readFile(join(process.cwd(), "public", "logo.png"));
  const src = `data:image/png;base64,${logo.toString("base64")}`;
  return new ImageResponse(
    (
      <div style={{ width: "100%", height: "100%", display: "flex", flexDirection: "column", justifyContent: "space-between", padding: 72, background: "#0a0a0a", color: "#ffffff" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 20 }}>
          <img src={src} width={64} height={64} alt="" />
          <span style={{ fontSize: 40, fontWeight: 600 }}>Kairos</span>
        </div>
        <div style={{ display: "flex", flexDirection: "column", fontSize: 76, fontWeight: 600, lineHeight: 1.05, letterSpacing: -2 }}>
          <span>The plant already knows.</span>
          <span style={{ color: "#ff3c00" }}>Nobody can find it in time.</span>
        </div>
        <span style={{ fontSize: 28, color: "#a3a09b" }}>Answers from a plant&apos;s own documents, with the source behind every one.</span>
      </div>
    ),
    size,
  );
}
