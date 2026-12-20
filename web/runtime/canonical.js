/**
 * Restricted portable canonical JSON parsing, serialization, and SHA-256 hashing.
 * Matches Python `retrywitness/canonical.py` semantics.
 */

export const MAX_JSON_BYTES = 262_144;
export const MAX_JSON_DEPTH = 32;
export const MAX_SAFE_INT = Number.MAX_SAFE_INTEGER;
export const MIN_SAFE_INT = -Number.MAX_SAFE_INTEGER;

export class CanonicalJsonError extends Error {
  constructor(message) {
    super(message);
    this.name = "CanonicalJsonError";
  }
}

function hasLoneSurrogate(str) {
  for (let i = 0; i < str.length; i++) {
    const code = str.charCodeAt(i);
    if (code >= 0xd800 && code <= 0xdbff) {
      const next = i + 1 < str.length ? str.charCodeAt(i + 1) : 0;
      if (next >= 0xdc00 && next <= 0xdfff) {
        i++;
      } else {
        return true;
      }
    } else if (code >= 0xdc00 && code <= 0xdfff) {
      return true;
    }
  }
  return false;
}

function codePointCompare(a, b) {
  const iterA = a[Symbol.iterator]();
  const iterB = b[Symbol.iterator]();
  while (true) {
    const nextA = iterA.next();
    const nextB = iterB.next();
    if (nextA.done && nextB.done) return 0;
    if (nextA.done) return -1;
    if (nextB.done) return 1;
    const cpA = nextA.value.codePointAt(0);
    const cpB = nextB.value.codePointAt(0);
    if (cpA !== cpB) return cpA < cpB ? -1 : 1;
  }
}

export function parseCanonicalJson(raw) {
  if (typeof raw !== "string") {
    throw new CanonicalJsonError("Input must be a string");
  }
  const encoded = new TextEncoder().encode(raw);
  if (encoded.byteLength > MAX_JSON_BYTES) {
    throw new CanonicalJsonError(`JSON input exceeds ${MAX_JSON_BYTES} bytes`);
  }

  let pos = 0;
  const len = raw.length;

  function skipWs() {
    while (pos < len) {
      const ch = raw[pos];
      if (ch === " " || ch === "\t" || ch === "\n" || ch === "\r") pos++;
      else break;
    }
  }

  function parseString() {
    pos++; // skip '"'
    let out = "";
    while (pos < len) {
      const ch = raw[pos++];
      if (ch === '"') {
        if (hasLoneSurrogate(out)) {
          throw new CanonicalJsonError("Invalid Unicode surrogate in string");
        }
        return out;
      }
      if (ch === "\\") {
        if (pos >= len) throw new CanonicalJsonError("Unterminated escape");
        const esc = raw[pos++];
        if (esc === '"' || esc === "\\" || esc === "/") out += esc;
        else if (esc === "b") out += "\b";
        else if (esc === "f") out += "\f";
        else if (esc === "n") out += "\n";
        else if (esc === "r") out += "\r";
        else if (esc === "t") out += "\t";
        else if (esc === "u") {
          const hex = raw.slice(pos, pos + 4);
          if (!/^[0-9a-fA-F]{4}$/.test(hex)) {
            throw new CanonicalJsonError("Invalid \\u escape");
          }
          pos += 4;
          out += String.fromCharCode(parseInt(hex, 16));
        } else {
          throw new CanonicalJsonError(`Invalid escape \\${esc}`);
        }
      } else {
        if (ch.charCodeAt(0) < 0x20) {
          throw new CanonicalJsonError("Unescaped control character in string");
        }
        out += ch;
      }
    }
    throw new CanonicalJsonError("Unterminated string");
  }

  function parseNumber() {
    const start = pos;
    if (raw[pos] === "-") pos++;
    if (pos >= len) throw new CanonicalJsonError("Invalid number");
    if (raw[pos] === "0") {
      pos++;
    } else if (raw[pos] >= "1" && raw[pos] <= "9") {
      while (pos < len && raw[pos] >= "0" && raw[pos] <= "9") pos++;
    } else {
      throw new CanonicalJsonError("Invalid number");
    }
    if (pos < len && (raw[pos] === "." || raw[pos] === "e" || raw[pos] === "E")) {
      throw new CanonicalJsonError("Floating-point and exponent numbers are not permitted");
    }
    const token = raw.slice(start, pos);
    if (token === "-0") {
      throw new CanonicalJsonError("Negative-zero token '-0' is not permitted");
    }
    const num = Number(token);
    if (!Number.isSafeInteger(num) || num < MIN_SAFE_INT || num > MAX_SAFE_INT) {
      throw new CanonicalJsonError(`Integer ${token} is outside JS safe-integer range`);
    }
    return num;
  }

  function parseValue(depth) {
    if (depth > MAX_JSON_DEPTH) {
      throw new CanonicalJsonError(`JSON nesting exceeds maximum depth of ${MAX_JSON_DEPTH}`);
    }
    skipWs();
    if (pos >= len) throw new CanonicalJsonError("Unexpected end of JSON");
    const ch = raw[pos];
    if (ch === '"') return parseString();
    if (ch === "{") {
      pos++;
      skipWs();
      const obj = Object.create(null);
      const seen = new Set();
      if (raw[pos] === "}") {
        pos++;
        return obj;
      }
      while (true) {
        skipWs();
        if (raw[pos] !== '"') throw new CanonicalJsonError("Expected string key");
        const key = parseString();
        if (seen.has(key)) {
          throw new CanonicalJsonError(`Duplicate JSON object key: ${JSON.stringify(key)}`);
        }
        seen.add(key);
        skipWs();
        if (raw[pos] !== ":") throw new CanonicalJsonError("Expected ':'");
        pos++;
        const val = parseValue(depth + 1);
        Object.defineProperty(obj, key, {
          value: val,
          enumerable: true,
          writable: true,
          configurable: true,
        });
        skipWs();
        if (raw[pos] === "}") {
          pos++;
          return obj;
        }
        if (raw[pos] !== ",") throw new CanonicalJsonError("Expected ',' or '}'");
        pos++;
      }
    }
    if (ch === "[") {
      pos++;
      skipWs();
      const arr = [];
      if (raw[pos] === "]") {
        pos++;
        return arr;
      }
      while (true) {
        arr.push(parseValue(depth + 1));
        skipWs();
        if (raw[pos] === "]") {
          pos++;
          return arr;
        }
        if (raw[pos] !== ",") throw new CanonicalJsonError("Expected ',' or ']'");
        pos++;
      }
    }
    if (raw.startsWith("true", pos)) {
      pos += 4;
      return true;
    }
    if (raw.startsWith("false", pos)) {
      pos += 5;
      return false;
    }
    if (raw.startsWith("null", pos)) {
      pos += 4;
      return null;
    }
    if (ch === "-" || (ch >= "0" && ch <= "9")) {
      return parseNumber();
    }
    throw new CanonicalJsonError(`Unexpected token at position ${pos}`);
  }

  const result = parseValue(0);
  skipWs();
  if (pos !== len) {
    throw new CanonicalJsonError("Trailing characters after JSON value");
  }
  return result;
}

export function canonicalizeValue(value, depth = 0) {
  if (depth > MAX_JSON_DEPTH) {
    throw new CanonicalJsonError(`JSON nesting exceeds maximum depth of ${MAX_JSON_DEPTH}`);
  }
  if (value === null) return "null";
  if (typeof value === "boolean") return value ? "true" : "false";
  if (typeof value === "number") {
    if (!Number.isSafeInteger(value) || value < MIN_SAFE_INT || value > MAX_SAFE_INT) {
      throw new CanonicalJsonError(`Invalid or unsafe number: ${value}`);
    }
    return Object.is(value, -0) ? "0" : String(value);
  }
  if (typeof value === "string") {
    if (hasLoneSurrogate(value)) {
      throw new CanonicalJsonError("Invalid Unicode surrogate in string");
    }
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return "[" + value.map((v) => canonicalizeValue(v, depth + 1)).join(",") + "]";
  }
  if (typeof value === "object") {
    const keys = Object.keys(value).sort(codePointCompare);
    const parts = keys.map((k) => {
      if (hasLoneSurrogate(k)) {
        throw new CanonicalJsonError("Invalid Unicode surrogate in object key");
      }
      return `${JSON.stringify(k)}:${canonicalizeValue(value[k], depth + 1)}`;
    });
    return "{" + parts.join(",") + "}";
  }
  throw new CanonicalJsonError(`Unsupported type: ${typeof value}`);
}

export async function sha256Digest(canonicalStr) {
  const bytes = new TextEncoder().encode(canonicalStr);
  const hashBuf = await globalThis.crypto.subtle.digest("SHA-256", bytes);
  const hex = Array.from(new Uint8Array(hashBuf))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
  return `sha256:${hex}`;
}

export async function canonicalDigest(value) {
  return sha256Digest(canonicalizeValue(value));
}
