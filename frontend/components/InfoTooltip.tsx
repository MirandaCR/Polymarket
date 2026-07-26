'use client'
import { useState } from 'react'

// Small "?" icon that reveals a plain-language explanation on hover/tap —
// so technical labels (RSI, Kelly, edge, drawdown...) never require the
// user to already know what a trading term means.
export function InfoTooltip({ text }: { text: string }) {
  const [open, setOpen] = useState(false)
  return (
    <span
      className="relative inline-flex items-center"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      onClick={(e) => { e.stopPropagation(); setOpen(o => !o) }}
    >
      <span
        className="inline-flex items-center justify-center w-3.5 h-3.5 rounded-full text-[8px] font-bold cursor-help select-none"
        style={{ background: 'var(--border-bright)', color: 'var(--text)' }}
      >
        ?
      </span>
      {open && (
        <span
          className="absolute z-50 left-1/2 -translate-x-1/2 top-full mt-1.5 w-56 rounded-lg border p-2.5 text-[10px] leading-snug shadow-xl"
          style={{ background: 'var(--bg-card2)', borderColor: 'var(--border-bright)', color: 'var(--text)' }}
        >
          {text}
        </span>
      )}
    </span>
  )
}
