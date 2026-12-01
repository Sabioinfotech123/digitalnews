import { useEffect, useRef, useState, type FC, type KeyboardEvent } from 'react'
import { fetchRAGHealth, generateLegalAnswer } from '@/api/rag'
import { useLanguage } from '@/app/providers/LanguageProvider'
import { ChatMessageItem } from '@/components/ai-assistant/ChatMessageItem'
import { ExampleQuestions } from '@/components/ai-assistant/ExampleQuestions'
import type { ChatMessage, RAGHealthResponse } from '@/types/rag'
import { getApiErrorMessage } from '@/utils/apiError'
import './AIAssistantPage.scss'

const MAX_QUESTION_CHARS = 500

export const AIAssistantPage: FC = () => {
  const { t } = useLanguage()
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [inputText, setInputText] = useState('')
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [health, setHealth] = useState<RAGHealthResponse | null>(null)
  const [healthStatus, setHealthStatus] = useState<'checking' | 'connected' | 'disconnected'>('checking')

  const messagesEndRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  // Check RAG database and pgvector health on mount
  useEffect(() => {
    let active = true
    ;(async () => {
      try {
        const res = await fetchRAGHealth()
        if (!active) return
        setHealth(res)
        setHealthStatus(res.status === 'connected' ? 'connected' : 'disconnected')
      } catch {
        if (!active) return
        setHealthStatus('disconnected')
      }
    })()
    return () => {
      active = false
    }
  }, [])

  // Scroll to bottom when messages update
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  const handleSend = async (questionToSend?: string) => {
    const rawQuestion = questionToSend ?? inputText
    const question = rawQuestion.trim()
    if (!question || isSubmitting) return

    const userMessageId = `user-${Date.now()}`
    const assistantMessageId = `assistant-${Date.now() + 1}`

    const userMsg: ChatMessage = {
      id: userMessageId,
      sender: 'user',
      text: question,
      timestamp: Date.now(),
    }

    const placeholderAssistantMsg: ChatMessage = {
      id: assistantMessageId,
      sender: 'assistant',
      text: '',
      question,
      timestamp: Date.now() + 1,
      isLoading: true,
    }

    setMessages((prev) => [...prev, userMsg, placeholderAssistantMsg])
    setInputText('')
    setIsSubmitting(true)

    try {
      const response = await generateLegalAnswer({
        question,
        top_k: 5,
      })

      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantMessageId
            ? {
                ...m,
                text: response.answer,
                question,
                citations: response.citations,
                evidenceSufficient: response.evidence_sufficient,
                disclaimer: response.disclaimer,
                warning: response.warning,
                metrics: {
                  executionTimeMs: response.execution_time_ms,
                  retrievalTimeMs: response.retrieval_time_ms,
                  llmGenerationTimeMs: response.llm_generation_time_ms,
                },
                isLoading: false,
              }
            : m
        )
      )
    } catch (err) {
      const errorMsg = getApiErrorMessage(err, 'Failed to generate legal answer.')
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantMessageId
            ? {
                ...m,
                text: '',
                question,
                error: errorMsg,
                isLoading: false,
              }
            : m
        )
      )
    } finally {
      setIsSubmitting(false)
      setTimeout(() => textareaRef.current?.focus(), 50)
    }
  }

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      if (!isSubmitting) {
        void handleSend()
      }
    }
  }

  const handleClearChat = () => {
    if (isSubmitting) return
    setMessages([])
    setInputText('')
    setTimeout(() => textareaRef.current?.focus(), 50)
  }

  return (
    <main className="ai-assistant-page">
      <div className="ai-assistant-page__container">
        {/* Header Bar */}
        <header className="ai-assistant-page__header">
          <div className="ai-assistant-page__header-main">
            <div className="ai-assistant-page__header-title-row">
              <i className="fa-solid fa-scale-balanced ai-assistant-page__header-icon" aria-hidden="true" />
              <h1 className="ai-assistant-page__title">{t('aiAssistant.title')}</h1>
            </div>
            <p className="ai-assistant-page__subtitle">{t('aiAssistant.subtitle')}</p>
          </div>

          <div className="ai-assistant-page__header-actions">
            {/* Status indicator */}
            <div
              className={`ai-assistant-page__status-pill ai-assistant-page__status-pill--${healthStatus}`}
              title={health?.message || 'Database connection status'}
            >
              <span className="ai-assistant-page__status-dot" />
              <span>
                {healthStatus === 'connected'
                  ? t('aiAssistant.statusConnected')
                  : healthStatus === 'checking'
                  ? t('aiAssistant.statusChecking')
                  : t('aiAssistant.statusDisconnected')}
              </span>
            </div>

            {messages.length > 0 ? (
              <button
                type="button"
                className="ai-assistant-page__clear-btn"
                onClick={handleClearChat}
                disabled={isSubmitting}
                aria-label={t('aiAssistant.clearChat')}
              >
                <i className="fa-solid fa-arrow-rotate-left" aria-hidden="true" />
                <span>{t('aiAssistant.clearChat')}</span>
              </button>
            ) : null}
          </div>
        </header>

        {/* Disclaimer Bar */}
        <div className="ai-assistant-page__disclaimer-banner" role="note">
          <i className="fa-solid fa-circle-exclamation" aria-hidden="true" />
          <span>{t('aiAssistant.disclaimerNotice')}</span>
        </div>

        {/* Chat / Content Scroll Area */}
        <div className="ai-assistant-page__chat-window">
          {messages.length === 0 ? (
            <div className="ai-assistant-page__welcome">
              <div className="ai-assistant-page__welcome-hero">
                <i className="fa-solid fa-landmark-dome ai-assistant-page__hero-icon" aria-hidden="true" />
                <h2>Telangana High Court Legal Intelligence</h2>
                <p>{t('aiAssistant.subtitle')}</p>
              </div>

              <ExampleQuestions
                onSelectQuestion={(q) => void handleSend(q)}
                disabled={isSubmitting}
              />
            </div>
          ) : (
            <div className="ai-assistant-page__message-list">
              {messages.map((msg) => (
                <ChatMessageItem
                  key={msg.id}
                  message={msg}
                  onRetry={(q) => void handleSend(q)}
                />
              ))}
              <div ref={messagesEndRef} />
            </div>
          )}
        </div>

        {/* Input Bar */}
        <footer className="ai-assistant-page__input-container">
          <form
            className="ai-assistant-page__input-form"
            onSubmit={(e) => {
              e.preventDefault()
              void handleSend()
            }}
          >
            <textarea
              ref={textareaRef}
              className="ai-assistant-page__textarea"
              value={inputText}
              maxLength={MAX_QUESTION_CHARS}
              placeholder={t('aiAssistant.placeholder')}
              onChange={(e) => setInputText(e.target.value)}
              onKeyDown={handleKeyDown}
              disabled={isSubmitting}
              rows={2}
              aria-label="Legal Question Input"
            />

            <div className="ai-assistant-page__input-bottom">
              <span className="ai-assistant-page__char-counter">
                {inputText.length}/{MAX_QUESTION_CHARS} {t('aiAssistant.charLimit')}
              </span>

              <button
                type="submit"
                className="ai-assistant-page__send-btn"
                disabled={!inputText.trim() || isSubmitting}
                aria-label={t('aiAssistant.send')}
              >
                {isSubmitting ? (
                  <i className="fa-solid fa-spinner fa-spin" aria-hidden="true" />
                ) : (
                  <i className="fa-solid fa-paper-plane" aria-hidden="true" />
                )}
                <span>{t('aiAssistant.send')}</span>
              </button>
            </div>
          </form>
        </footer>
      </div>
    </main>
  )
}
