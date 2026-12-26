"use client";

import { Bar, BarChart, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AXIS, SERIES, TONE_VAR, TOOLTIP, downsample, type ChartTone } from "../charts";
import { ChartTooltip } from "./chart-tooltip";

export interface BarListItem {
  label: string;
  value: number;
  tone?: ChartTone;
}

/** Horizontal ranked bars — category labels left, values encoded as length.
 *  Long labels truncate on the axis; the tooltip shows the full label. */
export function BarList({
  data,
  height = 220,
  valueFormat,
  showPercentage = false,
  axisWidth = 120,
}: {
  data: BarListItem[];
  height?: number;
  valueFormat?: (v: number) => string;
  /** Opt in only when the provided rows are a complete whole. */
  showPercentage?: boolean;
  /** Width of the label axis; narrow it for short labels such as "#1". */
  axisWidth?: number;
}) {
  const rows = downsample(data);
  const total = data.reduce((sum, row) => sum + row.value, 0);
  const chartRows = rows.map((row) => ({
    ...row,
    fill: row.tone ? TONE_VAR[row.tone] : SERIES[0],
    displayValue: `${valueFormat ? valueFormat(row.value) : String(row.value)}${showPercentage && total > 0 ? ` (${Math.round((row.value / total) * 100)}%)` : ""}`,
  }));
  // One readable summary, with full labels, instead of a tab stop named by the truncated axis text.
  const summary = chartRows.map((r) => `${r.label} ${r.displayValue}`).join(", ");
  return (
    <div role="img" aria-label={summary}>
    <ResponsiveContainer width="100%" height={height}>
      <BarChart accessibilityLayer={false} data={chartRows} layout="vertical" margin={{ top: 0, right: 64, bottom: 0, left: 0 }} barCategoryGap="24%">
        <XAxis type="number" hide />
        <YAxis
          type="category"
          dataKey="label"
          width={axisWidth}
          {...AXIS}
          tickFormatter={(v: string) => (v.length > 16 ? `${v.slice(0, 15)}…` : v)}
        />
        <Tooltip {...TOOLTIP} content={<ChartTooltip valueFormat={valueFormat} />} />
        <Bar dataKey="value" name="Value" maxBarSize={28} isAnimationActive={false}>
          <LabelList dataKey="displayValue" position="right" fill="var(--ink)" style={{ fontSize: 11, fontWeight: 600 }} />
        </Bar>
      </BarChart>
    </ResponsiveContainer>
    </div>
  );
}
