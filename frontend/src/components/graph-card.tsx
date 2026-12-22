import { Icon, type IconName } from "@/components/icon";
import { cn } from "@/lib/utils";

/** The size of every card, so a layout can place cards by these numbers. It fits a two-line name. */
export const CARD_W = 196;
export const CARD_H = 68;

/** One box on the knowledge graph and the blast radius: an icon, a name, and what it is. The record the
 *  drawing is about is filled like a chosen filter; other equipment only has its icon in accent. */
export function GraphCard({
  icon,
  name,
  caption,
  centre = false,
  equipment = false,
  selected = false,
}: {
  icon: IconName;
  name: string;
  caption: React.ReactNode;
  centre?: boolean;
  equipment?: boolean;
  selected?: boolean;
}) {
  return (
    <div
      style={{ width: CARD_W, minHeight: CARD_H }}
      title={name}
      className={cn(
        "flex items-center gap-2.5 border px-2 py-1 text-left",
        centre ? "border-accent bg-accent-soft" : "border-line bg-surface",
        selected && "border-accent ring-3 ring-accent",
      )}
    >
      <span
        className={cn(
          "grid size-8 shrink-0 place-items-center",
          centre ? "bg-accent text-on-accent" : equipment ? "bg-accent-soft text-accent-on-soft" : "bg-surface-2 text-muted",
        )}
      >
        <Icon name={icon} size={16} />
      </span>
      <span className="min-w-0">
        <span className="line-clamp-2 break-words text-caption font-semibold leading-tight text-ink">{name}</span>
        <span className="block text-micro text-muted">{caption}</span>
      </span>
    </div>
  );
}
