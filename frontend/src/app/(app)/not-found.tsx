import { ButtonLink } from "@/components/ui";
import { LinkArrow } from "@/components/icon";

// notFound() from a workspace page (an asset, brief or document id that does not exist): rendered
// inside the shell, so a div rather than a second <main>, in the same frame as the other pages.
export default function AppNotFound() {
  return (
    <div className="mx-auto max-w-[1400px]">
      <div className="flex flex-col items-center gap-4 border border-line bg-surface px-6 py-12 text-center">
        <h1 className="max-w-md font-display text-title font-medium leading-snug text-pretty text-ink">Not Found</h1>
        <p className="-mt-2 max-w-md text-body text-muted">
          That page or record doesn&rsquo;t exist, or your account cannot see it. The link may be out of date.
        </p>
        <ButtonLink href="/overview" variant="primary">
          Back to the workspace<LinkArrow />
        </ButtonLink>
      </div>
    </div>
  );
}
