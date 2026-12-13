import { useState } from 'react';
import { ChevronDown, ChevronRight, Cpu, CheckCircle2, AlertCircle } from 'lucide-react';

export default function AgentToolTrace({ toolTrace = [], trace = [], modelUsed = '' }) {
  const [expanded, setExpanded] = useState(false);
  const items = toolTrace?.length > 0 ? toolTrace : trace || [];

  if (items.length === 0 && !modelUsed) {
    return null;
  }

  const hasErrors = items.some((item) => item.status === 'error');

  return (
    <div className="mb-2.5 overflow-hidden rounded-[10px] border border-[var(--bm-border)] bg-[var(--bm-elevated)] text-[13px]">
      <button
        type="button"
        onClick={() => setExpanded((value) => !value)}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-[var(--bm-text-secondary)] transition-colors hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
      >
        <span className="flex min-w-0 items-center gap-2 font-medium">
          <Cpu className="h-4 w-4 shrink-0 text-[var(--bm-accent)]" />
          <span className="truncate">
            {items.length > 0
              ? `Executed ${items.length} tool${items.length === 1 ? '' : 's'}`
              : 'Agent response'}
          </span>
          {modelUsed && (
            <span className="rounded-md border border-[var(--bm-border)] bg-[var(--bm-panel)] px-2 py-0.5 font-mono text-[11.5px] text-[var(--bm-text-muted)]">
              {modelUsed}
            </span>
          )}
          {hasErrors && (
            <span className="text-[11.5px] font-medium text-amber-400">
              (warning)
            </span>
          )}
        </span>
        {items.length > 0 &&
          (expanded ? (
            <ChevronDown className="h-4 w-4 shrink-0 text-[var(--bm-text-muted)]" />
          ) : (
            <ChevronRight className="h-4 w-4 shrink-0 text-[var(--bm-text-muted)]" />
          ))}
      </button>

      {expanded && items.length > 0 && (
        <div className="space-y-2 border-t border-[var(--bm-border)] p-2.5">
          {items.map((item, idx) => (
            <div
              key={`${item.tool}-${idx}`}
              className="rounded-lg border border-[var(--bm-border)] bg-[var(--bm-panel)] px-3 py-2"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  {item.status === 'error' ? (
                    <AlertCircle className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                  ) : (
                    <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                  )}
                  <span className="font-mono text-[12.5px] font-semibold text-[var(--bm-text-bright)]">
                    {item.tool}
                  </span>
                </div>
                {item.server && (
                  <span className="text-[11.5px] text-[var(--bm-text-muted)]">
                    {item.server}
                  </span>
                )}
              </div>
              {item.args && Object.keys(item.args).length > 0 && (
                <p className="mt-1 truncate font-mono text-[12px] text-[var(--bm-text-muted)]">
                  args: {JSON.stringify(item.args)}
                </p>
              )}
              {item.result_preview && (
                <p className="mt-1 line-clamp-2 text-[12.5px] leading-relaxed text-[var(--bm-text-secondary)]">
                  {item.result_preview}
                </p>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
