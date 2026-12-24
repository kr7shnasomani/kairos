"use client";

import { useEffect, useState } from "react";
import { alertsState, turnAlertsOff, turnAlertsOn, type AlertsState } from "@/lib/alerts";
import { plainError } from "@/lib/utils";
import { PillSwitch } from "@/components/theme-toggle";

const HELP: Record<AlertsState, string> = {
  on: "A notification when a brief arrives or a review passes its deadline, even when Kairos is closed.",
  off: "A notification when a brief arrives or a review passes its deadline, even when Kairos is closed.",
  blocked: "Notifications are blocked for this site. Allow them in your browser's site settings, then reload this page.",
  unsupported: "This browser cannot show alerts from Kairos.",
};

/** Settings row: alerts on this device. The browser holds the state, so it is asked and never copied. */
export function AlertsToggle() {
  const [state, setState] = useState<AlertsState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    alertsState().then((s) => { if (alive) setState(s); }).catch(() => { if (alive) setState("unsupported"); });
    return () => { alive = false; };
  }, []);

  async function toggle() {
    setBusy(true);
    setError(null);
    try {
      if (state === "on") {
        await turnAlertsOff();
        setState("off");
      } else {
        setState(await turnAlertsOn());
      }
    } catch (e) {
      setError(`Alerts could not be changed. ${e instanceof Error ? plainError(e) : ""}`.trim());
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-11 items-center justify-between gap-4 py-4">
      <div>
        <p className="text-body font-medium">Alerts on this device</p>
        <p className="mt-0.5 text-caption text-muted">{busy ? "Asking your browser. The first time can take a minute." : state ? HELP[state] : "Checking this browser."}</p>
        {error && <p role="alert" className="mt-1 text-caption text-danger">{error}</p>}
      </div>
      {(state === "on" || state === "off") && (
        <PillSwitch on={state === "on"} onClick={toggle} disabled={busy} label="Alerts on this device" />
      )}
    </div>
  );
}
