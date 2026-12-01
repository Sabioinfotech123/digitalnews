import type { FC } from 'react'
import './CitationBadge.scss'

interface CitationBadgeProps {
  citationId: string
  onClick?: (id: string) => void
}

export const CitationBadge: FC<CitationBadgeProps> = ({ citationId, onClick }) => {
  return (
    <button
      type="button"
      className="citation-badge"
      title={`View citation ${citationId}`}
      onClick={(e) => {
        e.stopPropagation()
        onClick?.(citationId)
      }}
      aria-label={`Citation reference ${citationId}`}
    >
      <span className="citation-badge__bracket">[</span>
      <span className="citation-badge__text">{citationId}</span>
      <span className="citation-badge__bracket">]</span>
    </button>
  )
}
