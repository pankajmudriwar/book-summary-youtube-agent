import { GoogleGenAI, GenerateContentConfig } from '@google/genai';

export const GEMINI_MODELS = [
  'gemini-4-hydrogen',
  'gemini-3.8-flash',
  'gemini-3.5-flash-lite',
] as const;

export const GEMINI_PER_MODEL_TIMEOUT_MS = 45_000;
export const GEMINI_MAX_RETRIES_PER_MODEL = 2;
const RETRY_BASE_DELAYS_MS = [2_500, 6_000] as const;
/** Don't start a Gemini attempt with less than this much time left before deadlineAt. */
const GEMINI_MIN_ATTEMPT_MS = 5_000;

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
  maxRetriesPerModel?: number;
  /** Absolute epoch ms after which no new attempt starts and timeouts are capped. */
  deadlineAt?: number;
  onModelAttempt?: (model: string, modelIndex: number, retryAttempt: number) => void | Promise<void>;
  onWarning?: (message: string) => void | Promise<void>;
  onSuccess?: (model: string) => void | Promise<void>;
}

/**
 * Detect whether an API error or error message represents a transient/retryable failure
 * such as 503 UNAVAILABLE, 429 RESOURCE_EXHAUSTED, 500/504 spikes, or timeouts.
 */
export function isTransientGeminiError(err: unknown): boolean {
  if (!err) return false;

  if (typeof err === 'object') {
    const rec = err as Record<string, unknown>;
    const cause = (rec.cause && typeof rec.cause === 'object' ? rec.cause : null) as Record<string, unknown> | null;
    const status = Number(rec.status ?? rec.statusCode ?? rec.code ?? cause?.status ?? 0);
    if ([429, 500, 502, 503, 504].includes(status)) {
      return true;
    }
  }

  const msg = (err instanceof Error ? err.message : String(err)).toLowerCase();
  const transientPatterns = [
    '503',
    '429',
    '500',
    '504',
    'unavailable',
    'high demand',
    'overloaded',
    'resource_exhausted',
    'rate limit',
    'quota exceeded',
    'timeout',
    'timed out',
    'deadline exceeded',
    'try again later',
    'internal error',
  ];

  return transientPatterns.some((pattern) => msg.includes(pattern));
}

function formatErrorSummary(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  return raw.replace(/\s+/g, ' ').trim().slice(0, 180);
}

function sleepWithJitter(baseMs: number): Promise<number> {
  const jitterMs = Math.floor(Math.random() * 750);
  const totalMs = baseMs + jitterMs;
  return new Promise((resolve) => setTimeout(() => resolve(totalMs), totalMs));
}

/**
 * Shared resilient Gemini helper for all text/JSON calls across the app.
 *
 * Fallback chain: gemini-4-hydrogen -> gemini-3.8-flash -> gemini-3.5-flash-lite.
 * Each model gets up to 2 exponential-backoff retries on transient 503/429/5xx/timeout errors,
 * with a strict 45s per-attempt timeout guard before switching to the next model.
 */
export async function generateWithFallback(
  contents: string,
  config: GenerateContentConfig = {},
  options: GeminiAttemptOptions = {},
): Promise<string> {
  const client = getGeminiClient();
  const timeoutMs = options.timeoutMs ?? GEMINI_PER_MODEL_TIMEOUT_MS;
  const maxRetries = options.maxRetriesPerModel ?? GEMINI_MAX_RETRIES_PER_MODEL;
  let lastError: Error | null = null;

  for (let modelIdx = 0; modelIdx < GEMINI_MODELS.length; modelIdx++) {
    const model = GEMINI_MODELS[modelIdx];
    const nextModel = GEMINI_MODELS[modelIdx + 1];

    for (let retry = 0; retry <= maxRetries; retry++) {
      const controller = new AbortController();
      let timer: ReturnType<typeof setTimeout> | undefined;

      let attemptTimeoutMs = timeoutMs;
      if (options.deadlineAt !== undefined) {
        const remainingMs = options.deadlineAt - Date.now();
        if (remainingMs < GEMINI_MIN_ATTEMPT_MS) {
          throw new Error(
            `Gemini time budget exhausted before ${model} could be tried` +
              (lastError ? ` (last error: ${formatErrorSummary(lastError)})` : ''),
          );
        }
        attemptTimeoutMs = Math.min(timeoutMs, remainingMs);
      }

      try {
        if (options.onModelAttempt) {
          await options.onModelAttempt(model, modelIdx, retry);
        }

        const timeoutPromise = new Promise<never>((_, reject) => {
          timer = setTimeout(() => {
            controller.abort();
            reject(
              new Error(`Gemini model ${model} timed out after ${Math.round(attemptTimeoutMs / 1000)}s`),
            );
          }, attemptTimeoutMs);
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
          if (options.onSuccess) {
            await options.onSuccess(model);
          }
          return response.text;
        }

        throw new Error(`Gemini model ${model} returned an empty response`);
      } catch (err: unknown) {
        const errObj = err instanceof Error ? err : new Error(String(err));
        const errSummary = formatErrorSummary(errObj);
        lastError = errObj;

        const transient = isTransientGeminiError(errObj);
        const canRetrySameModel = transient && retry < maxRetries;

        if (canRetrySameModel) {
          const baseDelay = RETRY_BASE_DELAYS_MS[retry] ?? RETRY_BASE_DELAYS_MS[RETRY_BASE_DELAYS_MS.length - 1];
          const delaySec = (baseDelay / 1000).toFixed(1);
          const warnMsg = `Gemini ${model} transient error (${errSummary}) — retrying attempt ${retry + 2}/${maxRetries + 1} after ~${delaySec}s`;
          console.warn(`[Gemini] ${warnMsg}`);
          if (options.onWarning) {
            await options.onWarning(warnMsg);
          }
          if (
            options.deadlineAt !== undefined &&
            options.deadlineAt - Date.now() - baseDelay < GEMINI_MIN_ATTEMPT_MS
          ) {
            break;
          }
          await sleepWithJitter(baseDelay);
          continue;
        }

        // Either non-transient error or retries exhausted for this model -> switch to next model
        if (nextModel) {
          const reason = transient
            ? `after ${maxRetries + 1} attempts (${errSummary})`
            : `(${errSummary})`;
          const switchMsg = `Gemini ${model} unavailable ${reason} — failing over to ${nextModel}`;
          console.warn(`[Gemini] ${switchMsg}`);
          if (options.onWarning) {
            await options.onWarning(switchMsg);
          }
        }
        break;
      } finally {
        if (timer) clearTimeout(timer);
      }
    }
  }

  throw lastError || new Error('All Gemini model fallbacks failed');
}
