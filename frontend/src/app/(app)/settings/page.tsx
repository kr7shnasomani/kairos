"use client";

import { PageHeader } from "@/components/ui";
import { SystemTabs } from "@/components/system-tabs";
import { ThemeToggle, ContrastToggle } from "@/components/theme-toggle";
import { AlertsToggle } from "@/components/alerts-toggle";
import { useRole } from "@/components/use-role";

export default function SettingsPage() {
  // The auditor role is read-only: it gets no briefs and the API refuses its device.
  const role = useRole();
  const canGetAlerts = role !== null && role !== "compliance";
  return (
    <div data-testid="settings-workspace" className="mx-auto max-w-[1400px]">
      <SystemTabs />
      <PageHeader
        title="System Settings"
        info="Tune how Kairos looks on this device, and whether it may alert you here. These are stored in this browser, so they follow the device and not your account."
      />

      <section data-testid="settings-panel" aria-labelledby="settings-display" className="mt-8 max-w-3xl rounded-xl border border-line bg-surface p-5 shadow-sm sm:p-8">
        <h2 id="settings-display" className="font-display text-title font-medium text-ink">Display</h2>
        <div className="mt-1 divide-y divide-line">
          <div className="flex min-h-11 items-center justify-between gap-4 py-4">
            <div>
              <p className="text-body font-medium">Dark mode</p>
              <p className="mt-0.5 text-caption text-muted">
                Only the colours change, never the layout.
              </p>
            </div>
            <ThemeToggle appearance="switch" />
          </div>
          <div className="flex min-h-11 items-center justify-between gap-4 py-4">
            <div>
              <p className="text-body font-medium">High contrast</p>
              <p className="mt-0.5 text-caption text-muted">
                Works with light or dark. Stronger text, borders and status colours for bright sun or a dim screen.
              </p>
            </div>
            <ContrastToggle />
          </div>
        </div>
      </section>

      {canGetAlerts && (
        <section aria-labelledby="settings-alerts" className="mt-4 max-w-3xl rounded-xl border border-line bg-surface p-5 shadow-sm sm:p-8">
          <h2 id="settings-alerts" className="font-display text-title font-medium text-ink">Alerts</h2>
          <div className="mt-1"><AlertsToggle /></div>
        </section>
      )}
    </div>
  );
}
