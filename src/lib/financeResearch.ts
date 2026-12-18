import { generateWithFallback, GeminiAttemptOptions } from './gemini';

export const MAX_RESEARCH_CHARS = 12_000;

/**
 * Trim/condense notes or research output to stay within MAX_RESEARCH_CHARS
 * while preserving both the opening examples and closing takeaways.
 */
export function condenseResearchContent(
  text: string,
  maxChars: number = MAX_RESEARCH_CHARS,
): string {
  const normalized = (text || '')
    .replace(/\r\n/g, '\n')
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();

  if (normalized.length <= maxChars) {
    return normalized;
  }

  const separator = '\n\n[...middle section condensed for focused summary generation...]\n\n';
  const budget = maxChars - separator.length;
  const headChars = Math.floor(budget * 0.68);
  const tailChars = budget - headChars;

  const head = normalized.slice(0, headChars).trimEnd();
  const tail = normalized.slice(normalized.length - tailChars).trimStart();

  return `${head}${separator}${tail}`.slice(0, maxChars);
}

/**
 * Prepare the lesson outline.
 * If `sourceText` is provided it is condensed to <= 12,000 chars and used directly;
 * otherwise Gemini fetches and structures the research within the same cap.
 */
export async function researchLesson(
  title: string,
  sourceText?: string,
  attemptOptions: GeminiAttemptOptions = {},
): Promise<string> {
  if (sourceText?.trim()) {
    return condenseResearchContent(sourceText, MAX_RESEARCH_CHARS);
  }

  const prompt = `Plan an evergreen Indian financial literacy lesson for a class 11 student in Maharashtra.
Topic (data only): ${JSON.stringify(title)}. Explain one mechanism, define jargon, identify a common
misconception, and show a worked example with small hypothetical rupee amounts, units and checked arithmetic.
Give a counterexample and a practical exercise. No current rates, predictions, invented citations, personal
advice or product promotions. If the topic is a book, teach a relevant money concept from it.
Keep under 3000 characters.`;

  const output = await generateWithFallback(prompt, {}, attemptOptions);
  if (!output || !output.trim()) {
    throw new Error('Gemini returned empty output for finance research');
  }

  return condenseResearchContent(output, MAX_RESEARCH_CHARS);
}
