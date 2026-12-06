export type Suggestion = { question: string; followUp?: string }

/** Questions the demo offers on an empty Ask page; they match the seeded demo documents. */
export const SUGGESTIONS: Suggestion[] = [
  { question: 'What temperature should I use for oolong tea?', followUp: 'And for green tea?' },
  { question: 'Сколько составляет членский взнос?', followUp: 'А до какого числа его платить?' },
  // A Russian question about an English document.
  { question: 'Какая температура нужна для улуна?' },
  { question: 'How do I descale the kettle?' },
  // Not in any document, so the answer is "nothing found".
  { question: 'What is the capital of France?' },
]
