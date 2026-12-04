import { Type } from '@google/genai';
import { generateWithFallback, GeminiAttemptOptions, GEMINI_MODELS } from './gemini';
import { condenseResearchContent, MAX_RESEARCH_CHARS } from './bookResearch';
import type { GeneratedScript, NarrationSegment } from './types';

export interface ScriptGenerationResult extends GeneratedScript {
  modelUsed: string;
}

/**
 * Generate a natural, human-spoken Marathi YouTube narration script + emotional
 * narration segments + SEO metadata for a book.
 */
export async function generateScript(
  bookTitle: string,
  author: string,
  researchContent: string,
  attemptOptions: GeminiAttemptOptions = {},
): Promise<ScriptGenerationResult> {
  const safeResearch = condenseResearchContent(researchContent, MAX_RESEARCH_CHARS);

  const prompt = `You are a beloved, top-performing Marathi storyteller and podcaster known for turning life-changing books into deeply relatable, warm, and unforgettable Marathi audio-visual stories.

Using the research below, produce a COMPLETE YouTube video package for the book "${bookTitle}" by ${author}.

## RESEARCH CONTENT
${safeResearch}

## CRITICAL VOICE & MARATHI STYLE RULES (MUST FOLLOW)
1. **Natural Spoken Marathi — NOT Textbook Translation:** Write the way a thoughtful, articulate Marathi friend talks over coffee or on a top Marathi podcast. Avoid stiff, literal English-to-Marathi word-for-word phrasing.
2. **Authentic Conversational Transitions:** Weave natural spoken Marathi connectors smoothly throughout the narration, such as:
   - "खरं सांगायचं तर..."
   - "आता नीट विचार करा..."
   - "मग यातून काय शिकायचं?"
   - "एक मिनिट थांबा आणि स्वतःला विचारा..."
   - "पण खरी गंमत इथून पुढे सुरू होते..."
3. **Human Rhythm & Sentence Variety:** Mix short, punchy impactful lines with warmer, reflective storytelling sentences. Address the listener directly as "तुम्ही" and "आपण". Include relatable everyday Marathi examples and rhetorical questions.
4. **Natural Punctuation Pacing Cues:** Use punctuation purposefully so Gemini 3.8 TTS acts with authentic human cadence:
   - Use "..." for thoughtful beats and reflection
   - Use "—" for dramatic emphasis or mid-thought pivots
   - Use "?" and "!" for genuine curiosity and vocal inflection
5. **Natural Code-Mixed Loanwords in Devanagari:** Keep English concepts ONLY where native Marathi speakers naturally use them in speech, written strictly in clean Devanagari phonetics (e.g., "माइंडसेट", "फोकस", "सिस्टीम", "हॅबिट्स", "कॉन्फिडन्स") so pronunciation flows effortlessly.
6. **Clean Plain Spoken Text Only:** Inside every "text_marathi" and "script_marathi", write STRICTLY plain Devanagari spoken words + punctuation. NEVER include stage directions (like "Say warmly:", "[pause]", "[music]", "(laughs)", "<pause>", "<breath>") or markdown symbols (*, #) because TTS reads text verbatim.

## OUTPUT REQUIREMENTS

### youtube_title
- Mix Marathi + English for maximum CTR
- Under 90 characters
- Include power words and the book title
- Example style: "या एका सवयीने संपूर्ण आयुष्य बदलतं! | Atomic Habits Summary in Marathi"

### youtube_description
- Compelling Marathi overview (150-250 words)
- Include 3-5 timestamps
- End with 8-10 hashtags mixing Marathi and English
- Include a warm subscribe CTA

### youtube_tags
- 15-20 keywords mixing Marathi and English
- Include book title, author name, genre, and discovery terms like "book summary marathi", "पुस्तक सारांश", "marathi podcast"

### narration_segments (4 to 6 segments totaling 650-900 words across all segments)
Break the narration into 4 to 6 expressive narrative blocks for Gemini 3.8 Flash TTS acting direction:
1. "hook" (40-70 words) — style: "Warm, curious, conversational Marathi storyteller; slightly leaning in to grab attention with natural pitch variation"
2. "context" (90-140 words) — style: "Calm, grounded, clear mid-paced narration with friendly warmth"
3. "lesson_1" (150-220 words) — style: "Engaging, expressive storytelling pace; slight emphasis on key words and natural pauses between ideas"
4. "lesson_2" (150-220 words) — style: "Thoughtful, reflective, empathetic conversational tone with expressive vocal dynamics"
5. "lesson_3" (120-180 words) — style: "Uplifting, clear, confident storytelling tone building toward actionable insight"
6. "closing" (50-80 words) — style: "Heartfelt, inspiring, measured slower pace with emotional weight and sincere warmth"

Each segment's "style" field must be an English vocal direction string for the TTS actor, and "text_marathi" must be clean spoken Marathi Devanagari prose.

### script_marathi
- Full concatenated plain Devanagari script joining all narration_segments cleanly with blank lines between sections, with NO section labels, NO stage directions, and NO markdown symbols.`;

  const responseSchema = {
    type: Type.OBJECT,
    properties: {
      youtube_title: { type: Type.STRING },
      youtube_description: { type: Type.STRING },
      youtube_tags: {
        type: Type.ARRAY,
        items: { type: Type.STRING },
      },
      narration_segments: {
        type: Type.ARRAY,
        items: {
          type: Type.OBJECT,
          properties: {
            section: { type: Type.STRING },
            style: { type: Type.STRING },
            text_marathi: { type: Type.STRING },
          },
          required: ['section', 'style', 'text_marathi'],
        },
      },
      script_marathi: { type: Type.STRING },
    },
    required: [
      'youtube_title',
      'youtube_description',
      'youtube_tags',
      'narration_segments',
      'script_marathi',
    ],
  };

  let modelUsed: string = GEMINI_MODELS[0];
  const rawText = await generateWithFallback(
    prompt,
    {
      responseMimeType: 'application/json',
      responseSchema,
    },
    {
      ...attemptOptions,
      onSuccess: async (model) => {
        modelUsed = model;
        if (attemptOptions.onSuccess) {
          await attemptOptions.onSuccess(model);
        }
      },
    },
  );

  if (!rawText) {
    throw new Error('Gemini returned no output for script generation');
  }

  // Strip possible markdown code fence wrappers
  const cleanedJson = rawText
    .replace(/^```(?:json)?\s*/i, '')
    .replace(/\s*```$/i, '')
    .trim();

  let parsed: GeneratedScript;
  try {
    parsed = JSON.parse(cleanedJson);
  } catch (parseErr) {
    throw new Error(
      `Failed to parse Gemini script JSON (${modelUsed}): ${
        parseErr instanceof Error ? parseErr.message : String(parseErr)
      }`,
    );
  }

  // Clean each narration segment's spoken Marathi text
  const cleanedSegments: NarrationSegment[] = Array.isArray(parsed.narration_segments)
    ? parsed.narration_segments
        .map((seg) => ({
          section: (seg.section || 'section').trim(),
          style:
            (seg.style || '').trim() ||
            'Warm, natural, conversational Marathi storyteller with authentic pacing',
          text_marathi: cleanScript(seg.text_marathi || ''),
        }))
        .filter((seg) => seg.text_marathi.length > 0)
    : [];

  parsed.narration_segments = cleanedSegments;
  parsed.script_marathi =
    cleanedSegments.length > 0
      ? cleanedSegments.map((s) => s.text_marathi).join('\n\n')
      : cleanScript(parsed.script_marathi || '');
  parsed.youtube_title = cleanScript(parsed.youtube_title || '');

  if (!parsed.script_marathi) {
    throw new Error(`Gemini (${modelUsed}) generated an empty Marathi script`);
  }

  return {
    ...parsed,
    modelUsed,
  };
}

// ─── Helpers ─────────────────────────────────────────────────────────────────

/**
 * Strip markdown-style formatting symbols, vocal tags, and inline stage directions
 * that should not be spoken verbatim by TTS or displayed in subtitles.
 */
function cleanScript(text: string): string {
  return text
    .replace(/\*{1,3}/g, '') // bold / italic markers
    .replace(/#{1,6}\s?/g, '') // heading markers
    .replace(/\[(?:pause|music|intro|outro|sigh|laugh|beat|warmly|softly)\]/gi, '')
    .replace(/<[^>\n]{1,40}>/g, '') // stray angle-bracket vocal tags like <breath>, <pause>
    .replace(/^\s*(?:say\s+warmly|tone|style|narration)\s*:\s*/gim, '') // stray label prefixes
    .replace(/\n{3,}/g, '\n\n') // collapse excess newlines
    .trim();
}
