import type { Source } from "./api";

function wordPairs(text: string) {
  const words = text.toLowerCase().match(/[\p{L}\p{M}\p{N}]+/gu) ?? [];
  return new Set(words.slice(1).map((word, i) => `${words[i]} ${word}`));
}

/**
 * Puts the number of a source after the sentences that repeat its wording. The model does not cite by
 * itself, so a sentence that matches no source clearly is left without a number rather than guessed.
 */
export function withCitations(text: string, sources: Source[]): string {
  const passages = sources.map((s) => wordPairs(s.texts.join(" ")));

  const sourceOf = (sentence: string) => {
    const pairs = [...wordPairs(sentence)];
    const shared = passages.map((passage) => pairs.filter((p) => passage.has(p)).length);
    const best = Math.max(0, ...shared);
    return best >= 3 && best >= pairs.length / 2 ? shared.indexOf(best) + 1 : 0;
  };

  let inCode = false;
  return text
    .split("\n")
    .map((line) => {
      if (/^\s*```/.test(line)) inCode = !inCode;
      if (inCode || /^\s*(```|\||#)/.test(line)) return line;
      const sentences = line.trimEnd().split(/(?<=[.!?])(?=\s)/);
      const found = sentences.map(sourceOf);
      // Sentences in a row from one source share the number after the last of them
      return sentences.map((s, i) => (found[i] && found[i] !== found[i + 1] ? `${s}[${found[i]}](#cite-${found[i]})` : s)).join("");
    })
    .join("\n");
}
