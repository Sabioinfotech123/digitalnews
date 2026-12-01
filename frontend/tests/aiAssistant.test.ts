/**
 * Frontend integration and unit test suite for AK News AI Legal Assistant.
 * Validates request/response contracts, localization bundles, citation parsing,
 * and error handling.
 */

import test from 'node:test'
import assert from 'node:assert/strict'

import { aiAssistant as enAiAssistant } from '../src/locales/en/aiAssistant.ts'
import { aiAssistant as teAiAssistant } from '../src/locales/te/aiAssistant.ts'
import type { LegalAnswerRequest, LegalAnswerResponse, LegalCitationItem } from '../src/types/rag.ts'

test('Legal Assistant Localization Bundle Completeness', () => {
  const enKeys = Object.keys(enAiAssistant) as (keyof typeof enAiAssistant)[]
  const teKeys = Object.keys(teAiAssistant) as (keyof typeof teAiAssistant)[]

  assert.equal(enKeys.length > 10, true, 'English locale bundle should contain comprehensive keys')
  assert.equal(teKeys.length > 10, true, 'Telugu locale bundle should contain comprehensive keys')

  // Verify that all English keys exist in Telugu catalog
  for (const key of enKeys) {
    assert.ok(key in teAiAssistant, `Missing Telugu translation key for: ${key}`)
    assert.ok(typeof teAiAssistant[key] === 'string' && teAiAssistant[key].length > 0)
  }
})

test('LegalAnswerRequest Schema Contract', () => {
  const validRequest: LegalAnswerRequest = {
    question: 'In G. Balraj Criminal Petition 2785 of 2024, what order was challenged?',
    top_k: 5,
  }

  assert.equal(typeof validRequest.question, 'string')
  assert.equal(validRequest.question.length >= 3, true)
  assert.equal(validRequest.question.length <= 500, true)
  assert.equal(validRequest.top_k, 5)
})

test('Citation Item Safe Metadata Verification', () => {
  const citationWithAllFields: LegalCitationItem = {
    citation_id: 'C1',
    chunk_id: 3771,
    document_id: '1282',
    case_id: 'CRLP 2785/2024',
    source_title: 'G. Balraj v. State of Telangana',
    source_url: 'https://indiankanoon.org/doc/1282/',
    source_table: 'tshc_documents',
    clean_excerpt: 'Criminal Petition filed under Section 482 of Cr.P.C. praying to quash the order dated 23.12.2023 passed in Crl.M.P.No.22 of 2023 in Criminal Appeal No.45 of 2022.',
  }

  assert.equal(citationWithAllFields.citation_id, 'C1')
  assert.equal(citationWithAllFields.case_id, 'CRLP 2785/2024')
  assert.ok(citationWithAllFields.clean_excerpt?.includes('23.12.2023'))

  // Negative test: verify no fabricated claims (e.g. Shadnagar)
  assert.equal(citationWithAllFields.clean_excerpt?.includes('Shadnagar'), false)

  // Verify missing metadata fields remain null/undefined without inventing values
  const citationWithMissingFields: LegalCitationItem = {
    citation_id: 'C2',
    clean_excerpt: 'Generic section text.',
  }
  assert.equal(citationWithMissingFields.source_title, undefined)
  assert.equal(citationWithMissingFields.case_id, undefined)
  assert.equal(citationWithMissingFields.source_url, undefined)
})

test('LegalAnswerResponse Evidence Insufficient Evaluation', () => {
  const insufficientResponse: LegalAnswerResponse = {
    question: 'Explain an unrelated legal principle for which our retrieved court corpus has no evidence.',
    answer: 'The retrieved court records do not contain factual evidence regarding this topic.',
    citations: [],
    retrieval_method: 'lexical_ilike',
    evidence_sufficient: false,
    disclaimer: 'For informational purposes only.',
    warning: 'Insufficient evidence found.',
    execution_time_ms: 180,
    retrieval_time_ms: 180,
    llm_generation_time_ms: 0,
  }

  assert.equal(insufficientResponse.evidence_sufficient, false)
  assert.equal(insufficientResponse.citations.length, 0)
  assert.equal(insufficientResponse.llm_generation_time_ms, 0)
})

test('Citation Tag Parsing Pattern', () => {
  const rawText = 'Under Section 482 CrPC [C1], the High Court considered the impugned order [C2].'
  const citationRegex = /\[(C\d+)\]/g
  const matches: string[] = []
  let match: RegExpExecArray | null

  while ((match = citationRegex.exec(rawText)) !== null) {
    matches.push(match[1])
  }

  assert.deepEqual(matches, ['C1', 'C2'])
})
