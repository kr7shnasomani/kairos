"use client";

// Recharts plot elements for the SLA dashboard. Each helper returns a RAW
// chart element — ChartContainer supplies the ResponsiveContainer, so these
// must not wrap themselves (bar-list.tsx/donut.tsx are the standalone,
// self-wrapping variants and cannot sit in the ChartContainer plot slot).
import { Bar, BarChart, Cell, LabelList, Legend, Pie, PieChart, Tooltip, XAxis, YAxis } from "recharts";
import { AXIS, LEGEND, SERIES, TONE_VAR, TOOLTIP, type ChartTone } from "@/components/charts";
import { ChartTooltip } from "@/components/charts/chart-tooltip";
import { fmtCompact, fmtNum } from "@/lib/format";

export interface CountRow {
  label: string;
  value: number;
  tone?: ChartTone;
}

/** Horizontal bars — used for both the category ranking and the fixed
 *  days-overdue buckets (rows render in the order given, never re-sorted). */
export function rankedBars(data: CountRow[], title: string) {
  const rows = data.map((d) => ({ ...d, fill: d.tone ? TONE_VAR[d.tone] : SERIES[0] }));
  return (
    <BarChart data={rows} layout="vertical" margin={{ top: 0, right: 32, bottom: 0, left: 0 }} barCategoryGap="24%" accessibilityLayer aria-label={title}>
      <XAxis type="number" hide />
      <YAxis
        type="category"
        dataKey="label"
        width={150}
        {...AXIS}
        tickFormatter={(v: string) => (v.length > 24 ? `${v.slice(0, 23)}…` : v)}
      />
      <Tooltip {...TOOLTIP} content={<ChartTooltip valueFormat={(v) => fmtNum(v)} />} />
      <Bar dataKey="value" name="Items" isAnimationActive={false}>
        {/* The value axis is hidden, so each bar carries its count. */}
        <LabelList dataKey="value" position="right" className="tabular" style={{ fill: "var(--ink)", fontSize: 11, fontWeight: 600 }} />
      </Bar>
    </BarChart>
  );
}

/** Conflicts-vs-quarantine composition donut, grand total in the center. */
export function mixDonut(data: CountRow[], title: string) {
  const total = data.reduce((s, d) => s + d.value, 0);
  return (
    <PieChart accessibilityLayer aria-label={title}>
      <Pie
        data={data}
        dataKey="value"
        nameKey="label"
        cy="45%"
        innerRadius={60}
        outerRadius={90}
        paddingAngle={2}
        stroke="none"
        isAnimationActive={false}
        rootTabIndex={-1}
      >
        {data.map((d, i) => (
          <Cell key={d.label} fill={d.tone ? TONE_VAR[d.tone] : SERIES[i % SERIES.length]} />
        ))}
      </Pie>
      <text x="50%" y="45%" dy={-4} textAnchor="middle" dominantBaseline="middle" className="tabular" style={{ fill: "var(--ink)", fontSize: 22, fontWeight: 600 }}>
        {fmtCompact(total)}
      </text>
      <text x="50%" y="45%" dy={16} textAnchor="middle" dominantBaseline="middle" style={{ fill: "var(--muted)", fontSize: 11 }}>
        overdue
      </text>
      <Legend {...LEGEND} />
      <Tooltip {...TOOLTIP} content={<ChartTooltip />} />
    </PieChart>
  );
}
