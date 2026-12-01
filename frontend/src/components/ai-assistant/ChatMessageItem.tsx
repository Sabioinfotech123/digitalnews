import { useState, type FC } from 'react'
import type { ChatMessage } from '@/types/rag'
import { useLanguage } from '@/app/providers/LanguageProvider'
import { AnswerContent } from './AnswerContent'
import { CitationCard } from './CitationCard'
import './ChatMessageItem.scss'

interface ChatMessageItemProps {
  message: ChatMessage
  onRetry?: (query: string) => void
}

export const ChatMessageItem: FC<ChatMessageItemProps> = ({ message, onRetry }) => {
  const { t } = useLanguage()
  const [highlightedCitationId, setHighlightedCitationId] = useState<string | null>(null)

  const isUser = message.sender === 'user'

  const handleCitationClick = (citationId: string) => {
    setHighlightedCitationId(citationId)
    const element = document.getElementById(`citation-${citationId}`)
    if (element) {
      element.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    }
  }

  const formatTime = (ts: number) => {
    return new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  }

  if (isUser) {
    return (
      <div className="chat-message-item chat-message-item--user">
        <div className="chat-message-item__bubble chat-message-item__bubble--user">
          <p className="chat-message-item__text">{message.text}</p>
          <span className="chat-message-item__timestamp">{formatTime(message.timestamp)}</span>
        </div>
        <div className="chat-message-item__avatar chat-message-item__avatar--user" aria-hidden="true">
          <i className="fa-solid fa-user" />
        </div>
      </div>
    )
  }

  return (
    <div className="chat-message-item chat-message-item--assistant">
      <div className="chat-message-item__avatar chat-message-item__avatar--assistant" aria-hidden="true">
        <i className="fa-solid fa-scale-balanced" />
      </div>

      <div className="chat-message-item__bubble chat-message-item__bubble--assistant">
        {message.isLoading ? (
          <div className="chat-message-item__loading" aria-label="Processing legal inquiry">
            <span className="chat-message-item__loading-dot" />
            <span className="chat-message-item__loading-dot" />
            <span className="chat-message-item__loading-dot" />
            <span className="chat-message-item__loading-text">
              Retrieving court records & generating answer...
            </span>
          </div>
        ) : message.error ? (
          <div className="chat-message-item__error" role="alert">
            <div className="chat-message-item__error-header">
              <i className="fa-solid fa-circle-exclamation" aria-hidden="true" />
              <strong>{t('aiAssistant.errorTitle')}</strong>
            </div>
            <p className="chat-message-item__error-detail">{message.error}</p>
            {onRetry ? (
                <button
                    type="button"
                    className="chat-message-item__retry-btn"
                    onClick={() => onRetry(message.question || message.text)}
                >
                    <i className="fa-solid fa-arrow-rotate-right" aria-hidden="true" />
                    <span>{t('aiAssistant.errorRetry')}</span>
                </button>
            ) : null}
        </div>
    ) : (
          <>
            <AnswerContent
                text={message.text}
                evidenceSufficient={message.evidenceSufficient}
                disclaimer={message.disclaimer}
                warning={message.warning}
                metrics={message.metrics}
                onCitationClick={handleCitationClick}
            />

            {message.citations && message.citations.length > 0 ? (
              <div className="chat-message-item__citations">
                <h4 className="chat-message-item__citations-title">
                  <i className="fa-solid fa-book-bookmark" aria-hidden="true" />
                  <span>
                    {t('aiAssistant.citations')} ({message.citations.length})
                  </span>
                </h4>
                <div className="chat-message-item__citations-list">
                  {message.citations.map((c) => (
                    <CitationCard
                      key={c.citation_id}
                      citation={c}
                      isHighlighted={highlightedCitationId === c.citation_id}
                    />
                  ))}
                </div>
              </div>
            ) : null}
          </>
        )}

        <span className="chat-message-item__timestamp">{formatTime(message.timestamp)}</span>
      </div>
    </div>
  )
}
