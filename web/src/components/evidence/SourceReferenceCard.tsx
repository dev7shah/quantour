"use client";

import { useState } from "react";
import Link from "next/link";
import {
  Check,
  Copy,
  ExternalLink,
  FileText,
  Filter,
  Globe,
  ShieldAlert,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { SourceReferenceModel } from "@/lib/api/types";
import { useGlobalFilters } from "@/lib/filters";
import { formatChecksum, formatDate } from "@/lib/format";

interface SourceReferenceCardProps {
  source: SourceReferenceModel;
  onNavigate?: () => void;
  showFilterLink?: boolean;
}

export function SourceReferenceCard({
  source,
  onNavigate,
  showFilterLink = true,
}: SourceReferenceCardProps) {
  const { buildHref } = useGlobalFilters();
  const [copied, setCopied] = useState(false);

  const hasDocumentUrl = Boolean(source.document_url && source.document_url.trim());
  const hasLandingUrl = Boolean(
    source.landing_page_url && source.landing_page_url.trim(),
  );
  const hasChecksum = Boolean(
    source.sha256_checksum && source.sha256_checksum.trim(),
  );

  const handleCopyChecksum = async () => {
    if (!source.sha256_checksum) return;
    try {
      await navigator.clipboard.writeText(source.sha256_checksum);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard may be unavailable in restricted contexts.
    }
  };

  return (
    <div className="rounded-md border border-[#E2E8F0] bg-white p-3.5 shadow-2xs">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="primary" className="font-mono text-[10px]">
              {source.source_id}
            </Badge>
            {source.page_number !== null && source.page_number !== undefined ? (
              <Badge variant="secondary" className="font-mono text-[10px]">
                p. {source.page_number}
              </Badge>
            ) : null}
            {source.publication_date ? (
              <span className="font-mono text-[11px] text-[#475569]">
                {formatDate(source.publication_date)}
              </span>
            ) : null}
          </div>

          <h4 className="text-xs font-semibold leading-snug text-[#0F172A]">
            {source.title || source.source_id}
          </h4>

          {source.publisher ? (
            <p className="text-[11px] text-[#475569]">{source.publisher}</p>
          ) : null}
        </div>
      </div>

      {/* SHA-256 Checksum & URL provenance row */}
      <div className="mt-2.5 flex flex-wrap items-center gap-2 rounded border border-[#E2E8F0] bg-[#F6F8FA] px-2.5 py-1.5 text-[11px]">
        <span className="font-medium text-[#475569]">SHA-256:</span>
        {hasChecksum ? (
          <div className="flex items-center gap-1.5">
            <code
              className="font-mono text-[11px] text-[#0F172A]"
              title={source.sha256_checksum ?? undefined}
            >
              {formatChecksum(source.sha256_checksum, 12, 8)}
            </code>
            <button
              type="button"
              onClick={handleCopyChecksum}
              aria-label={`Copy SHA-256 checksum for ${source.source_id}`}
              className="inline-flex h-5 w-5 items-center justify-center rounded border border-transparent text-[#475569] hover:border-[#CBD5E1] hover:bg-white hover:text-[#0F172A] cursor-pointer"
            >
              {copied ? (
                <Check className="size-3 text-emerald-600" />
              ) : (
                <Copy className="size-3" />
              )}
            </button>
          </div>
        ) : (
          <span className="inline-flex items-center gap-1 text-amber-800">
            <ShieldAlert className="size-3" />
            Not cached / not yet published
          </span>
        )}
      </div>

      {/* Verbatim evidence snippet */}
      {source.evidence_snippet ? (
        <div className="mt-2.5">
          <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
            Verbatim Filing Snippet
          </div>
          <blockquote className="rounded border-l-2 border-[#1D4ED8] bg-slate-50 px-3 py-2 font-mono text-[11px] leading-relaxed text-[#0F172A] break-words whitespace-pre-wrap">
            {source.evidence_snippet}
          </blockquote>
        </div>
      ) : null}

      {/* Official Document & Landing URLs + Deep Link */}
      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[#E2E8F0] pt-2.5">
        {hasDocumentUrl ? (
          <Button variant="outline" size="xs" asChild>
            <a
              href={source.document_url!}
              target="_blank"
              rel="noopener noreferrer"
            >
              <FileText className="size-3 text-[#1D4ED8]" />
              Official PDF
              <ExternalLink className="size-2.5 opacity-70" />
            </a>
          </Button>
        ) : (
          <Badge variant="warning" className="text-[10px]">
            PDF URL Not Published
          </Badge>
        )}

        {hasLandingUrl ? (
          <Button variant="outline" size="xs" asChild>
            <a
              href={source.landing_page_url!}
              target="_blank"
              rel="noopener noreferrer"
            >
              <Globe className="size-3 text-[#475569]" />
              Source Portal
              <ExternalLink className="size-2.5 opacity-70" />
            </a>
          </Button>
        ) : null}

        {showFilterLink ? (
          <Button variant="secondary" size="xs" className="ml-auto" asChild>
            <Link
              href={buildHref("/evidence", { source_id: source.source_id })}
              onClick={onNavigate}
            >
              <Filter className="size-3" />
              Filter in Evidence Explorer
            </Link>
          </Button>
        ) : null}
      </div>
    </div>
  );
}
