// In demo mode the shared question list is off, so this browser keeps the ids of its own
// questions and shows only those. localStorage can throw (privacy mode, quota); every access
// is guarded, so a failure means an empty history, never a broken page.
import { ApiError, getQuestion } from '../api/client'
import type { QuestionSummaryOut } from '../api/types'

export const OWN_HISTORY_KEY = 'fontes.questions'
export const OWN_HISTORY_MAX = 30

/** The remembered question ids, newest first. */
export function ownQuestionIds(): string[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(OWN_HISTORY_KEY) ?? '[]')
    if (!Array.isArray(parsed)) return []
    return parsed.filter((x): x is string => typeof x === 'string')
  } catch {
    return []
  }
}

function save(ids: string[]): void {
  try {
    localStorage.setItem(OWN_HISTORY_KEY, JSON.stringify(ids))
  } catch {
    // Storage is unavailable: the history just is not kept.
  }
}

export function rememberQuestion(id: string): void {
  save([id, ...ownQuestionIds().filter((x) => x !== id)].slice(0, OWN_HISTORY_MAX))
}

export function forgetQuestion(id: string): void {
  save(ownQuestionIds().filter((x) => x !== id))
}

/** The summaries of this browser's questions. A pruned one (404) is forgotten and skipped;
 * any other error rejects. */
export async function loadOwnHistory(): Promise<QuestionSummaryOut[]> {
  const found = await Promise.all(
    ownQuestionIds().map(async (id): Promise<QuestionSummaryOut | null> => {
      try {
        const q = await getQuestion(id)
        return { id: q.id, question: q.question, label: q.label, follow_up_of: q.follow_up_of, created_at: q.created_at }
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) {
          forgetQuestion(id)
          return null
        }
        throw e
      }
    }),
  )
  return found.filter((q): q is QuestionSummaryOut => q !== null)
}
