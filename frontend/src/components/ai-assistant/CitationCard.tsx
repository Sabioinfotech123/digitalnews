import type { FC } from 'react'
import type { LegalCitationItem } from '@/types/rag'
import { useLanguage } from '@/app/providers/LanguageProvider'
import './CitationCard.scss'

interface CitationCardProps {
  citation: LegalCitationItem
  isHighlighted?: boolean
}

export const CitationCard: FC<CitationCardProps> = ({ citation, isHighlighted = false }) => {
  const { t } = useLanguage()

  // Safely display available verified data without inventing metadata
  const title = citation.source_title?.trim() || citation.case_id?.trim() || citation.document_id?.trim() || `Source ${citation.citation_id}`
  const caseId = citation.case_id?.trim()
  const sourceUrl = citation.source_url?.trim()
  const excerpt = citation.clean_excerpt?.trim()
  const table = citation.source_table?.trim()

  return (
    <article
      id={`citation-${citation.citation_id}`}
      className={`citation-card ${isHighlighted ? 'citation-card--highlighted' : ''}`}
      aria-label={`Citation ${citation.citation_id}`}
    >
      <header className="citation-card__header">
        <span className="citation-card__badge" aria-hidden="true">
          [{citation.citation_id}]
        </span>
        <div className="citation-card__heading">
          <h4 className="citation-card__title">{title}</h4>
          <span className="citation-card__court">
            {t('aiAssistant.courtNotice')}
            {table ? ` • ${table}` : ''}
          </span>
        </div>
      </header>

      {caseId && caseId !== title ? (
        <div className="citation-card__case-id">
          <strong>Case:</strong> <span>{caseId}</span>
        </div>
      ) : null}

      {excerpt ? (
        <div className="citation-card__excerpt-container">
          <span className="citation-card__excerpt-label">{t('aiAssistant.excerptLabel')}:</span>
          <blockquote className="citation-card__excerpt">
            "{excerpt}"
          </blockquote>
        </div>
      ) : null}

      {sourceUrl ? (
        <footer className="citation-card__footer">
          <a
            href={sourceUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="citation-card__url-link"
          >
            <i className="fa-solid fa-arrow-up-right-from-square" aria-hidden="true" />
            <span>{t('aiAssistant.viewOriginal')}</span>
          </a>
        </footer>
      ) : null}
    </article>
  )
}
