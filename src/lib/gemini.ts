import { GoogleGenAI, GenerateContentConfig } from '@google/genai';

export const GEMINI_MODELS = [
  'gemini-3.6-flash',
  'gemini-3.8-flash',
  'gemini-3.5-flash-lite',
] as const;

export const GEMINI_PER_MODEL_TIMEOUT_MS = 45_000;

let aiClient: GoogleGenAI | null = null;

export function getGeminiClient(): GoogleGenAI {
  if (!aiClient) {
    const apiKey = process.env.GEMINI_API_KEY;
    if (!apiKey) {
      throw new Error('GEMINI_API_KEY environment variable is not configured');
    }
    aiClient = new GoogleGenAI({ apiKey });
  }
  return aiClient;
}

export interface GeminiAttemptOptions {
  timeoutMs?: number;
  onModelAttempt?: (model: string, attemptIndex: number) => void | Promise<void>;
}

export interface GeminiGenerationResult {
  text: string;
  model: string;
}

/**
 * Call Gemini models with automatic fallbacks and a strict per-model timeout guard.
 * Primary: gemini-3.6-flash
 * Fallbacks: gemini-3.8-flash, gemini-3.5-flash-lite
 */
export async function generateWithFallbackDetailed(
  contents: string,
  config: GenerateContentConfig = {},
  options: GeminiAttemptOptions = {},
): Promise<GeminiGenerationResult> {
  const client = getGeminiClient();
  const timeoutMs = options.timeoutMs ?? GEMINI_PER_MODEL_TIMEOUT_MS;
  let lastError: Error | null = null;

  for (let i = 0; i < GEMINI_MODELS.length; i++) {
    const model = GEMINI_MODELS[i];
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;

    try {
      if (options.onModelAttempt) {
        await options.onModelAttempt(model, i);
      }

      const timeoutPromise = new Promise<never>((_, reject) => {
        timer = setTimeout(() => {
          controller.abort();
          reject(new Error(`Gemini model ${model} timed out after ${Math.round(timeoutMs / 1000)}s`));
        }, timeoutMs);
      });

      const generatePromise = client.models.generateContent({
        model,
        contents,
        config: {
          ...config,
          abortSignal: controller.signal,
        },
      });

      const response = await Promise.race([generatePromise, timeoutPromise]);

      if (response && response.text && response.text.trim()) {
        return { text: response.text, model };
      }

      throw new Error(`Gemini model ${model} returned an empty response`);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err);
      console.warn(`[Gemini] Model ${model} failed, attempting next fallback:`, msg.slice(0, 180));
      lastError = err instanceof Error ? err : new Error(msg);
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  throw lastError || new Error('All Gemini model fallbacks failed');
}

/**
 * Convenience wrapper returning only generated text.
 */
export async function generateWithFallback(
  contents: string,
  config: GenerateContentConfig = {},
  options: GeminiAttemptOptions = {},
): Promise<string> {
  const result = await generateWithFallbackDetailed(contents, config, options);
  return result.text;
}
