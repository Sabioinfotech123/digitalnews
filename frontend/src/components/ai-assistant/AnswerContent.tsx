import type { FC, ReactNode } from 'react'
import { useLanguage } from '@/app/providers/LanguageProvider'
import { CitationBadge } from './CitationBadge'
import './AnswerContent.scss'

interface AnswerContentProps {
  text: string
  evidenceSufficient?: boolean
  disclaimer?: string
  warning?: string | null
  metrics?: {
    executionTimeMs: number
    retrievalTimeMs: number
    llmGenerationTimeMs: number
  }
  onCitationClick?: (citationId: string) => void
}

/**
 * Splits formatted markdown/legal text and renders interactive citation badges for [C1], [C2], etc.
 */
function renderWithCitationBadges(rawText: string, onCitationClick?: (id: string) => void): ReactNode[] {
  const citationRegex = /\[(C\d+)\]/g
  const parts: ReactNode[] = []
  let lastIndex = 0
  let match: RegExpExecArray | null

  while ((match = citationRegex.exec(rawText)) !== null) {
    const textBefore = rawText.slice(lastIndex, match.index)
    if (textBefore) {
      parts.push(textBefore)
    }
    const citationId = match[1]
    parts.push(
      <CitationBadge
        key={`cite-${citationId}-${match.index}`}
        citationId={citationId}
        onClick={onCitationClick}
      />
    )
    lastIndex = match.index + match[0].length
  }

  const remaining = rawText.slice(lastIndex)
  if (remaining) {
    parts.push(remaining)
  }

  return parts
}

export const AnswerContent: FC<AnswerContentProps> = ({
  text,
  evidenceSufficient = true,
  disclaimer,
  warning,
  metrics,
  onCitationClick,
}) => {
  const { t } = useLanguage()

  // Format paragraphs and list items cleanly
  const paragraphs = text
    .split(/\n{2,}/)
    .map((p) => p.trim())
    .filter(Boolean)

  return (
    <div className="answer-content">
      {!evidenceSufficient ? (
        <div className="answer-content__evidence-alert" role="alert">
          <i className="fa-solid fa-triangle-exclamation" aria-hidden="true" />
          <div className="answer-content__evidence-text">
            <strong>{t('aiAssistant.insufficientEvidence')}</strong>
            <p>{t('aiAssistant.insufficientEvidenceNote')}</p>
          </div>
        </div>
      ) : null}

      {warning ? (
        <div className="answer-content__warning" role="note">
          <i className="fa-solid fa-circle-info" aria-hidden="true" />
          <span>{warning}</span>
        </div>
      ) : null}

      <div className="answer-content__body">
        {paragraphs.map((p, idx) => {
          if (p.startsWith('- ') || p.startsWith('* ')) {
            const listItems = p.split('\n').filter((l) => l.trim().length > 0)
            return (
              <ul key={idx} className="answer-content__list">
                {listItems.map((li, liIdx) => (
                  <li key={liIdx}>
                    {renderWithCitationBadges(li.replace(/^[-*]\s+/, ''), onCitationClick)}
                  </li>
                ))}
              </ul>
            )
          }
          return (
            <p key={idx} className="answer-content__paragraph">
              {renderWithCitationBadges(p, onCitationClick)}
            </p>
          )
        })}
      </div>

      {metrics ? (
        <div className="answer-content__metrics">
          <span className="answer-content__metric-tag">
            <i className="fa-solid fa-database" aria-hidden="true" />
            <span>
              {t('aiAssistant.retrievalTime')}: {Math.round(metrics.retrievalTimeMs)}ms
            </span>
          </span>
          {metrics.llmGenerationTimeMs > 0 ? (
            <span className="answer-content__metric-tag">
              <i className="fa-solid fa-microchip" aria-hidden="true" />
              <span>
                {t('aiAssistant.generationTime')}: {Math.round(metrics.llmGenerationTimeMs)}ms
              </span>
            </span>
          ) : null}
          <span className="answer-content__metric-tag answer-content__metric-tag--total">
            <i className="fa-solid fa-stopwatch" aria-hidden="true" />
            <span>
              {t('aiAssistant.totalTime')}: {Math.round(metrics.executionTimeMs)}ms
            </span>
          </span>
        </div>
      ) : null}

      {disclaimer ? (
        <footer className="answer-content__disclaimer">
          <i className="fa-solid fa-shield-halved" aria-hidden="true" />
          <span>{disclaimer}</span>
        </footer>
      ) : null}
    </div>
  )
}
