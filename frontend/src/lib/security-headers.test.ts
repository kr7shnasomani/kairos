import { describe, expect, it, vi } from "vitest";
import nextConfig, { contentSecurityPolicy } from "../../next.config";

// L2
describe("security headers", () => {
  it("ships CSP, nosniff, referrer and permissions policies on every route", async () => {
    const [rule] = await nextConfig.headers!();
    const h = Object.fromEntries(rule.headers.map((x) => [x.key, x.value]));
    expect(rule.source).toBe("/:path*");
    expect(h["X-Content-Type-Options"]).toBe("nosniff");
    expect(h["Referrer-Policy"]).toBe("strict-origin-when-cross-origin");
    expect(h["Permissions-Policy"]).toContain("microphone=(self)");
    expect(h["Content-Security-Policy"]).toContain("frame-ancestors 'none'");
  });

  it("allows only the API origin and the YouTube embed off-site", () => {
    const csp = contentSecurityPolicy("https://api.example.com/v1", false);
    expect(csp).toContain("connect-src 'self' https://api.example.com;");
    expect(csp).toContain("frame-src https://www.youtube-nocookie.com;");
    expect(csp).toContain("object-src 'none'");
    expect(csp).toContain("base-uri 'self'");
    expect(csp).not.toContain("unsafe-eval");
  });

  it("allows file storage, for uploads and the file preview, only when its address is set", () => {
    const csp = (url?: string) => contentSecurityPolicy("https://api.example.com", false, url);
    expect(csp("https://vault.s3.ap-south-1.amazonaws.com/x")).toContain("connect-src 'self' https://api.example.com https://vault.s3.ap-south-1.amazonaws.com;");
    expect(csp("https://vault.s3.ap-south-1.amazonaws.com")).toContain("frame-src https://www.youtube-nocookie.com https://vault.s3.ap-south-1.amazonaws.com;");
    expect(csp("https://vault.s3.ap-south-1.amazonaws.com")).toContain("img-src 'self' data: blob: https://vault.s3.ap-south-1.amazonaws.com;");
    expect(csp("")).toContain("connect-src 'self' https://api.example.com;");
    expect(csp("")).not.toContain("amazonaws");
  });

  it("allows eval only in development and survives a bad API url", () => {
    expect(contentSecurityPolicy("::nope", true)).toContain("'unsafe-eval'");
    expect(contentSecurityPolicy(undefined, false)).toContain("http://localhost:8000");
  });
});

describe("Google Analytics", () => {
  it("is allowed on the landing page alone, and only when the build has an id", async () => {
    const rules = async (id: string) => {
      vi.stubEnv("NEXT_PUBLIC_GA_ID", id);
      const all = await nextConfig.headers!();
      vi.unstubAllEnvs();
      return all.filter((r) => r.headers.some((h) => h.value.includes("googletagmanager"))).map((r) => r.source);
    };
    expect(await rules("")).toEqual([]);
    expect(await rules("G-TEST123")).toEqual(["/"]);
  });
});
