import { ButtonLink, Notice } from "@/components/ui";
import { LinkArrow } from "@/components/icon";

// notFound() from a workspace page (an asset, brief or document id that does not exist): rendered
// inside the shell, so a div rather than a second <main>, in the same frame as the other pages.
export default function AppNotFound() {
  return (
    <div className="mx-auto max-w-[1400px]">
      <Notice as="h1" icon="magnifying-glass" title="Not Found" reason="That page or record does not exist, or your account cannot see it. The link may be out of date.">
        <ButtonLink href="/overview" variant="primary">
          Back to the workspace<LinkArrow />
        </ButtonLink>
      </Notice>
    </div>
  );
}
