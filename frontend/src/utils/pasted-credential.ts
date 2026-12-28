/** Reads a credential the way a service hands it out: a `Basic …` / `Bearer …` line,
 * or a JSON fragment of a config holding one. Pure — the private keys form fills its
 * fields from the result, and the server stays the judge of every field. */

export type PasteProblem = 'noCredential' | 'manyCredentials' | 'manyAddresses';

interface Credential {
  /** `basicEncoded`: the base64 could not be turned back into `login:password`, it is sent as is. */
  scheme: 'bearer' | 'basic' | 'basicEncoded';
  value: string;
}

export type PastedCredential =
  | { kind: 'plain' }
  | { kind: 'problem'; problem: PasteProblem }
  | ({ kind: 'credential'; host: string | null; hadPath: boolean } & Credential);

/** `host[:port]` of a full http(s) address, and whether anything followed the host; null for any other text. */
export function parseAddress(text: string): { host: string; hadPath: boolean } | null {
  if (!/^https?:\/\//i.test(text) || !URL.canParse(text)) return null;
  const url = new URL(text);
  // A stored host without a port means 443, so plain http has to name its own.
  const port = url.port || (url.protocol === 'http:' ? '80' : '');
  return {
    host: url.hostname + (port ? `:${port}` : ''),
    hadPath: url.pathname !== '/' || !!url.search,
  };
}

function parseLine(text: string): Credential | null {
  const match = /^(?:Authorization\s*:\s*)?(Basic|Bearer)\s+(\S+)$/i.exec(text.trim());
  if (!match) return null;
  const [, scheme, token] = match;
  if (scheme.toLowerCase() === 'bearer') return { scheme: 'bearer', value: token };
  const plain = decodeLoginPassword(token);
  return plain === null ? { scheme: 'basicEncoded', value: token } : { scheme: 'basic', value: plain };
}

/** `login:password` behind a base64 token, or null when saving it would not give the same token back. */
function decodeLoginPassword(token: string): string | null {
  let plain: string;
  try {
    plain = atob(token);
  } catch {
    return null; // not base64: the caller keeps the token as it was given
  }
  // WHY: the server trims a value and encodes it as UTF-8, so an outer space or a
  // non-ASCII byte would come out as a different header.
  const survives = /^[\x20-\x7e]+$/.test(plain) && plain === plain.trim() && btoa(plain) === token;
  return survives && plain.includes(':') ? plain : null;
}

/** The object or array in the text; a fragment cut out of a config is completed first. */
function parseJsonTree(text: string): object | null {
  const body = text.replace(/,$/, '').trimEnd();
  if (!body) return null;
  for (const candidate of [body, `{${body}}`]) {
    try {
      const tree: unknown = JSON.parse(candidate);
      if (typeof tree === 'object' && tree !== null) return tree;
    } catch {
      // not JSON in this form: the next one, or a plain key
    }
  }
  return null;
}

function stringsIn(node: unknown): string[] {
  if (typeof node === 'string') return [node];
  if (typeof node !== 'object' || node === null) return [];
  return Object.values(node).flatMap(stringsIn);
}

export function readPastedCredential(pasted: string): PastedCredential {
  const text = pasted.trim();
  const line = parseLine(text);
  if (line) return { kind: 'credential', host: null, hadPath: false, ...line };

  const tree = parseJsonTree(text);
  if (!tree) {
    // Broken JSON is not a key either; the `":` keeps a password that starts with a bracket.
    const looksLikeJson = /^[{["]/.test(text) && /"\s*:/.test(text);
    return looksLikeJson ? { kind: 'problem', problem: 'noCredential' } : { kind: 'plain' };
  }

  const strings = [...new Set(stringsIn(tree))];
  const credentials = strings.map(parseLine).filter(c => c !== null);
  const addresses = strings.map(s => parseAddress(s.trim())).filter(a => a !== null);
  if (credentials.length === 0) return { kind: 'problem', problem: 'noCredential' };
  if (credentials.length > 1) return { kind: 'problem', problem: 'manyCredentials' };
  if (new Set(addresses.map(a => a.host)).size > 1) return { kind: 'problem', problem: 'manyAddresses' };
  return {
    kind: 'credential',
    host: addresses[0]?.host ?? null,
    hadPath: addresses.some(a => a.hadPath),
    ...credentials[0],
  };
}
