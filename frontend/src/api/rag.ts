/**
 * API client methods for Company RAG and AI Legal Assistant endpoints.
 * Integrates with standard AK News axios client.
 */

import type { AxiosRequestConfig } from 'axios'
import { apiClient } from '@/api/client'
import type {
    LegalAnswerRequest,
    LegalAnswerResponse,
    RAGHealthResponse,
    RAGSearchRequest,
    RAGSearchResponse,
} from '@/types/rag'

export async function fetchRAGHealth(): Promise<RAGHealthResponse> {
    const { data } = await apiClient.get<RAGHealthResponse>('/rag/health')
    return data
}

export async function searchRAG(payload: RAGSearchRequest): Promise<RAGSearchResponse> {
    const { data } = await apiClient.post<RAGSearchResponse>('/rag/search', payload)
    return data
}

export async function generateLegalAnswer(
  payload: LegalAnswerRequest,
  config?: AxiosRequestConfig,
): Promise<LegalAnswerResponse> {
  const { data } = await apiClient.post<LegalAnswerResponse>('/rag/answer', payload, {
    timeout: 60000,
    ...config,
  })
  return data
}

