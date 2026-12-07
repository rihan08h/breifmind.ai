import { useState } from 'react';
import { ChevronDown, ChevronRight, Cpu, CheckCircle2, AlertCircle } from 'lucide-react';

export default function AgentToolTrace({ toolTrace = [], modelUsed = '' }) {
  const [expanded, setExpanded] = useState(false);

  if ((!toolTrace || toolTrace.length === 0) && !modelUsed) {
    return null;
  }

  const hasErrors = toolTrace.some((item) => item.status === 'error');

  return (
    <div className="mb-2.5 rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-[11px]">
      <button
        type="button"
        onClick={() => setExpanded((value) => !value)}
        className="flex w-full items-center justify-between gap-2 text-left text-[#4D5871] hover:text-[#172033]"
      >
        <span className="flex items-center gap-1.5 font-medium">
          <Cpu className="h-3.5 w-3.5 text-[#405CF5]" />
          <span>
            {toolTrace.length > 0
              ? `Agent executed ${toolTrace.length} MCP tool${toolTrace.length === 1 ? '' : 's'}`
              : 'Agent response'}
          </span>
          {modelUsed && (
            <span className="rounded-md bg-white px-1.5 py-0.5 font-mono text-[10px] text-[#647087] border border-[#E7EAF2]">
              {modelUsed}
            </span>
          )}
          {hasErrors && (
            <span className="text-[10px] font-medium text-amber-600">
              (partial tool warning)
            </span>
          )}
        </span>
        {toolTrace.length > 0 &&
          (expanded ? (
            <ChevronDown className="h-3.5 w-3.5 text-[#8C96AA]" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-[#8C96AA]" />
          ))}
      </button>

      {expanded && toolTrace.length > 0 && (
        <div className="mt-2 space-y-1.5 border-t border-[#E7EAF2] pt-2">
          {toolTrace.map((item, idx) => (
            <div
              key={`${item.tool}-${idx}`}
              className="rounded-lg border border-[#E7EAF2] bg-white px-2.5 py-1.5"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  {item.status === 'error' ? (
                    <AlertCircle className="h-3 w-3 shrink-0 text-amber-500" />
                  ) : (
                    <CheckCircle2 className="h-3 w-3 shrink-0 text-emerald-500" />
                  )}
                  <span className="font-mono font-semibold text-[#172033]">
                    {item.tool}
                  </span>
                </div>
                {item.server && (
                  <span className="text-[10px] text-[#8C96AA]">{item.server}</span>
                )}
              </div>
              {item.args && Object.keys(item.args).length > 0 && (
                <p className="mt-1 truncate font-mono text-[10px] text-[#647087]">
                  args: {JSON.stringify(item.args)}
                </p>
              )}
              {item.result_preview && (
                <p className="mt-0.5 line-clamp-2 text-[10px] text-[#4D5871]">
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
