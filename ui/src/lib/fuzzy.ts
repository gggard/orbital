// A small fuzzy matcher for the ⌘K palette (issue #402): the query's
// characters must appear in the text in order (a subsequence), case
// insensitive. Higher scores for an exact match, then a prefix, then
// matches at word starts and runs of consecutive characters; gaps and long
// texts cost a little. No dependency: the palette matches a few hundred
// short strings (slugs, tags, groups, page names) per keystroke.

export interface FuzzyMatch {
  readonly score: number;
  /** Indices in the text of the matched characters, ascending. */
  readonly positions: readonly number[];
}

const BOUNDARY = /[\s\-_./:@]/;

function isWordStart(text: string, i: number): boolean {
  return i === 0 || BOUNDARY.test(text[i - 1]);
}

/** How well `query` matches `text`, or null if it doesn't. An empty query
 *  matches everything with score 0. */
export function fuzzyMatch(query: string, text: string): FuzzyMatch | null {
  const q = query.trim().toLowerCase();
  if (q === "") return { score: 0, positions: [] };
  const t = text.toLowerCase();
  if (q.length > t.length) return null;

  if (t === q) return { score: 1000, positions: range(0, q.length) };
  if (t.startsWith(q)) return { score: 800 - (t.length - q.length), positions: range(0, q.length) };
  const sub = t.indexOf(q);
  if (sub >= 0) {
    // a contiguous substring: better at a word start (e.g. "dash" in
    // "sales-dashboard") than in the middle of a word
    const start = isWordStart(t, sub) ? 600 : 400;
    return { score: start - sub - (t.length - q.length) / 10, positions: range(sub, sub + q.length) };
  }

  // a scattered subsequence: greedy, preferring the next word start when
  // the character is found there, so "sd" picks the s and d of
  // "sales-dashboard"; plain greedy if skipping ahead loses the match
  const positions = subsequence(q, t, true) ?? subsequence(q, t, false);
  if (positions === null) return null;
  let score = 100;
  for (let k = 0; k < positions.length; k++) {
    const i = positions[k];
    if (isWordStart(t, i)) score += 15;
    if (k > 0 && i === positions[k - 1] + 1) score += 10;
    else if (k > 0) score -= Math.min(i - positions[k - 1] - 1, 10);
  }
  score -= positions[0];
  score -= (t.length - q.length) / 10;
  // never above a contiguous match, however long the query
  return { score: Math.min(score, 399), positions };
}

function subsequence(q: string, t: string, preferWordStarts: boolean): number[] | null {
  const positions: number[] = [];
  let from = 0;
  for (const ch of q) {
    let found = -1;
    for (let i = from; i < t.length; i++) {
      if (t[i] !== ch) continue;
      if (found < 0) found = i;
      // (-2: with no position yet, nothing follows the last one)
      if (!preferWordStarts || isWordStart(t, i) || i === (positions.at(-1) ?? -2) + 1) {
        found = i;
        break;
      }
    }
    if (found < 0) return null;
    positions.push(found);
    from = found + 1;
  }
  return positions;
}

function isContiguous(positions: readonly number[]): boolean {
  return positions.every((p, i) => i === 0 || p === positions[i - 1] + 1);
}

function range(start: number, end: number): number[] {
  return Array.from({ length: end - start }, (_, i) => start + i);
}

export interface FuzzyField {
  readonly text: string;
  /** Multiplies this field's score; the main name is 1, others less. */
  readonly weight: number;
  /** Only a contiguous match counts (no scattered letters): for secondary
   *  fields, where scattered matches are mostly noise. */
  readonly substringOnly?: boolean;
}



/** Score of a multi-word query against an item's fields: every word must
 *  match at least one field (its best weighted match counts); null if any
 *  word matches none. */
export function fuzzyScore(query: string, fields: readonly FuzzyField[]): number | null {
  const words = query.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return 0;
  let total = 0;
  for (const word of words) {
    const best = bestFieldScore(word, fields);
    if (best === null) return null;
    total += best;
  }
  return total;
}

/** One word's best weighted match among the fields; null if none matches. */
function bestFieldScore(word: string, fields: readonly FuzzyField[]): number | null {
  let best: number | null = null;
  for (const field of fields) {
    const m = fuzzyMatch(word, field.text);
    if (m === null || (field.substringOnly && !isContiguous(m.positions))) continue;
    // keep every match above zero so a weak weighted one still counts
    const s = Math.max(m.score, 1) * field.weight;
    if (best === null || s > best) best = s;
  }
  return best;
}
