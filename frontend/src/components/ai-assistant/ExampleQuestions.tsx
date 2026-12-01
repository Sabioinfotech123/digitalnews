import type { FC } from 'react'
import { useLanguage } from '@/app/providers/LanguageProvider'
import './ExampleQuestions.scss'

interface ExampleQuestionsProps {
  onSelectQuestion: (question: string) => void
  disabled?: boolean
}

const EXAMPLES = [
  'What is Section 138 of the Negotiable Instruments Act, 1881?',
  'In G. Balraj Criminal Petition 2785 of 2024, what order was challenged and under which legal provision was the petition filed?',
  'Explain the legal significance of Section 482 CrPC in G. Balraj Criminal Petition 2785 of 2024.',
  'What are the essential grounds for quashing proceedings under Section 482 CrPC?',
]

export const ExampleQuestions: FC<ExampleQuestionsProps> = ({ onSelectQuestion, disabled = false }) => {
  const { t } = useLanguage()

  return (
    <div className="example-questions" aria-label="Suggested inquiries">
      <h3 className="example-questions__title">
        <i className="fa-solid fa-lightbulb" aria-hidden="true" />
        <span>{t('aiAssistant.examplesTitle')}</span>
      </h3>
      <div className="example-questions__grid">
        {EXAMPLES.map((q, idx) => (
          <button
            key={idx}
            type="button"
            className="example-questions__button"
            onClick={() => onSelectQuestion(q)}
            disabled={disabled}
          >
            <span className="example-questions__text">{q}</span>
            <i className="fa-solid fa-arrow-right example-questions__icon" aria-hidden="true" />
          </button>
        ))}
      </div>
    </div>
  )
}
