// ImageGuard: pure(ish) helpers for keeping image and PDF content away from
// the model. This module is deliberately independent of @opencode/plugin so it
// can be unit-tested with plain Bun.
//
// The guard is layered:
//   - the tool.execute wrapper stops known content loaders before they read bytes
//   - tool.execute.after removes media/file parts from every tool result
//   - session.prompt removes image/PDF prompt attachments and inline data URLs
//   - session.context/compaction/generate/title remove media/file parts from
//     the exact message array that is about to be sent to the model
//   - session.http.request / experimental.ws.send repair the wire body if
//     anything still slipped through, without throwing
//
// "Local static processing is fine": we do not try to stop tools from touching
// files locally. We stop their bytes from becoming model input.

import {
  closeSync,
  existsSync,
  mkdirSync,
  openSync,
  readFileSync,
  readSync,
  statSync,
  writeFileSync,
} from "node:fs"
import { homedir, tmpdir } from "node:os"
import { dirname, extname, isAbsolute, join, resolve } from "node:path"
import { fileURLToPath } from "node:url"

export const PLACEHOLDER =
  "[ImageGuard: image/PDF/media content was blocked before it reached the model to reduce token usage. Do not claim to have seen it. If reading it is truly necessary, consult the user and ask for a text description or a text extraction; otherwise continue without it.]"

const PLACEHOLDER_NOTE = (count: number) =>
  `[ImageGuard: removed ${count} image/PDF attachment${count === 1 ? "" : "s"} to reduce token usage. If you truly need the contents, consult the user and ask for a text description or a text extraction.]`

export function blockedToolMessage(tool: string, reason: string): string {
  return `[ImageGuard] Blocked ${tool}: ${reason}. It was not loaded, to reduce token usage and keep image/PDF content away from the model. If you truly need the contents, consult the user and ask for a text description or a text extraction. Otherwise continue without it and do not retry the same source.`
}

const HOME = process.env.HOME || homedir()

// Extensions that identify an image/PDF attachment or a tool result file part.
// `.svg` is included here because an SVG attachment can be rendered as an
// image. It is excluded from the read-tool block list: reading an SVG returns
// its text source, which is not image input (and embedded data URLs are
// scrubbed).
const MEDIA_EXTENSIONS = new Set([
  ".png",
  ".apng",
  ".jpg",
  ".jpeg",
  ".jpe",
  ".jfif",
  ".jif",
  ".gif",
  ".webp",
  ".bmp",
  ".dib",
  ".tif",
  ".tiff",
  ".avif",
  ".heic",
  ".heif",
  ".ico",
  ".cur",
  ".svg",
  ".svgz",
  ".pdf",
  ".psd",
  ".jp2",
  ".j2k",
  ".jxl",
  ".raw",
  ".cr2",
  ".cr3",
  ".nef",
  ".arw",
  ".dng",
  ".orf",
  ".rw2",
  ".pef",
  ".srw",
  ".x3f",
  ".pbm",
  ".pgm",
  ".ppm",
  ".pnm",
  ".xbm",
  ".xpm",
  ".emf",
  ".wmf",
  ".eps",
])

const READ_MEDIA_EXTENSIONS = new Set([...MEDIA_EXTENSIONS].filter((ext) => ext !== ".svg"))

const SCREENSHOT_TOOL = /screenshot|screencast|screen[-_ ]?capture|grab[-_ ]?screen/i
const IMAGE_TOOL = /(^|[^a-z])(image|images|vision|photo|picture|ocr|pdf)([^a-z]|$)/i
const READ_TOOL = /(^|[^a-z])(read|readfile|read_file|open|view|cat)([^a-z]|$)/i
const FETCH_TOOL = /(^|[^a-z])(fetch|webfetch|browse|browser|navigate|download|curl|wget)([^a-z]|$)/i
const RESOURCE_TOOL = /(^|[^a-z])(resource|resources|read_mcp_resource|mcp_read_resource)([^a-z]|$)/i

// `data:image/...` or `data:application/pdf...`, including non-base64 SVG data
// URLs. The payload stops at whitespace, a quote, or a closing parenthesis.
const DATA_URL_RE =
  /data:(?:image\/[a-z0-9.+-]+|application\/(?:x-)?pdf)(?:;[^,\s"')]*)?(?:;base64)?,[^\s"')]+/gi
const MEDIA_MIME_PREFIX = /^(?:image\/|application\/(?:x-)?pdf$|application\/acrobat$|application\/vnd\.pdf$)/i
const TEXTUAL_MIME =
  /^(?:text\/[a-z0-9.+-]+|application\/(?:json|ld\+json|xml|xhtml\+xml|yaml|x-yaml|javascript|ecmascript|typescript|x-typescript|graphql|sql|x-sh|x-shellscript|toml|x-toml|csv|x-csv|rtf|x-ndjson|ndjson|x-www-form-urlencoded))(?:;|$)/i
const TEXTUAL_SUFFIX = /\+(?:json|xml|yaml|yml|csv)$/i

export type SniffedMedia = {
  mime: string
  kind: "image" | "pdf"
}

export type ToolCheck =
  | { action: "allow" }
  | { action: "replace-read-path"; path: string; reason: string }
  | { action: "block"; reason: string; message: string }

export interface ToolCheckContext {
  placeholderPath: string
  sessionID?: string
  resolveSessionDir?: () => Promise<string | undefined>
}

export function ensurePlaceholderFile(): string {
  const candidates = [
    join(HOME, ".local", "state", "opencode", "image-guard", "placeholder.txt"),
    join(tmpdir(), "opencode-image-guard-placeholder.txt"),
  ]
  for (const file of candidates) {
    try {
      mkdirSync(dirname(file), { recursive: true })
      writeFileSync(file, `${PLACEHOLDER}\n`, "utf8")
      return file
    } catch {
      // try the next location
    }
  }
  return candidates[0]
}

export function isMediaMime(mime: unknown): boolean {
  if (typeof mime !== "string") return false
  return MEDIA_MIME_PREFIX.test(mime.trim().split(";")[0].trim())
}

export function isMediaExtension(name: unknown): boolean {
  if (typeof name !== "string") return false
  const clean = name.split(/[?#]/, 1)[0].toLowerCase()
  const dot = clean.lastIndexOf(".")
  if (dot < 0) return false
  return MEDIA_EXTENSIONS.has(clean.slice(dot))
}

function isReadMediaExtension(name: unknown): boolean {
  if (typeof name !== "string") return false
  const clean = name.split(/[?#]/, 1)[0].toLowerCase()
  const dot = clean.lastIndexOf(".")
  if (dot < 0) return false
  return READ_MEDIA_EXTENSIONS.has(clean.slice(dot))
}

export function isMediaDataUrl(uri: unknown): boolean {
  if (typeof uri !== "string") return false
  if (!/^data:/i.test(uri)) return false
  const head = uri.slice(0, 256)
  if (/^data:(?:image\/|application\/(?:x-)?pdf)/i.test(head)) return true
  // A data URL can lie about its type. Sniff the payload when it is base64.
  const comma = uri.indexOf(",")
  if (comma < 0) return false
  const meta = uri.slice(0, comma).toLowerCase()
  if (!meta.includes(";base64")) return false
  return sniffBase64(uri.slice(comma + 1)) !== undefined
}

export function sniffBytes(bytes: Uint8Array): SniffedMedia | undefined {
  if (bytes.length < 2) return undefined
  const b = bytes

  if (b.length >= 8 && b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4e && b[3] === 0x47 && b[4] === 0x0d && b[5] === 0x0a && b[6] === 0x1a && b[7] === 0x0a) {
    return { mime: "image/png", kind: "image" }
  }
  if (b.length >= 3 && b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) {
    return { mime: "image/jpeg", kind: "image" }
  }
  if (b.length >= 6 && ascii(b, 0, 6) === "GIF87a") return { mime: "image/gif", kind: "image" }
  if (b.length >= 6 && ascii(b, 0, 6) === "GIF89a") return { mime: "image/gif", kind: "image" }
  if (b.length >= 12 && ascii(b, 0, 4) === "RIFF" && ascii(b, 8, 4) === "WEBP") {
    return { mime: "image/webp", kind: "image" }
  }
  if (b.length >= 5 && ascii(b, 0, 5) === "%PDF-") return { mime: "application/pdf", kind: "pdf" }
  if (b.length >= 4 && ascii(b, 0, 4) === "%PDF") return { mime: "application/pdf", kind: "pdf" }
  if (b.length >= 4 && b[0] === 0x00 && b[1] === 0x00 && b[2] === 0x01 && b[3] === 0x00) {
    return { mime: "image/x-icon", kind: "image" }
  }
  if (b.length >= 4 && b[0] === 0x49 && b[1] === 0x49 && b[2] === 0x2a && b[3] === 0x00) {
    return { mime: "image/tiff", kind: "image" }
  }
  if (b.length >= 4 && b[0] === 0x4d && b[1] === 0x4d && b[2] === 0x00 && b[3] === 0x2a) {
    return { mime: "image/tiff", kind: "image" }
  }
  if (
    b.length >= 10 &&
    ascii(b, 0, 2) === "BM" &&
    b[6] === 0 &&
    b[7] === 0 &&
    b[8] === 0 &&
    b[9] === 0
  ) {
    return { mime: "image/bmp", kind: "image" }
  }
  if (b.length >= 4 && ascii(b, 0, 4) === "8BPS") return { mime: "image/vnd.adobe.photoshop", kind: "image" }
  if (b.length >= 12 && ascii(b, 4, 4) === "ftyp") {
    const brand = ascii(b, 8, 4).toLowerCase()
    if (brand === "avif" || brand === "avis") return { mime: "image/avif", kind: "image" }
    if (brand === "heic" || brand === "heix" || brand === "hevc" || brand === "hevx" || brand === "mif1" || brand === "msf1") {
      return { mime: "image/heic", kind: "image" }
    }
  }

  // SVG is text. Only inspect the beginning so we do not scan huge text files.
  const head = new TextDecoder().decode(b.slice(0, 512)).replace(/^\uFEFF/, "").trimStart()
  if (/^(?:<\?xml[^>]*>\s*)?<svg[\s>]/i.test(head)) return { mime: "image/svg+xml", kind: "image" }
  return undefined
}

function ascii(bytes: Uint8Array, offset: number, length: number): string {
  let out = ""
  for (let i = offset; i < offset + length && i < bytes.length; i++) out += String.fromCharCode(bytes[i])
  return out
}

export function sniffBase64(data: string): SniffedMedia | undefined {
  try {
    const clean = data.replace(/\s+/g, "").slice(0, 512)
    if (!clean) return undefined
    return sniffBytes(Buffer.from(clean, "base64"))
  } catch {
    return undefined
  }
}

export function sniffMediaFile(file: string, includeSvg = true): SniffedMedia | undefined {
  try {
    const stat = statSync(file)
    if (!stat.isFile()) return undefined
    const fd = openSync(file, "r")
    try {
      const buffer = Buffer.alloc(Math.min(512, Math.max(2, stat.size)))
      const read = readSync(fd, buffer, 0, buffer.length, 0)
      const found = sniffBytes(buffer.subarray(0, read))
      if (found && !includeSvg && found.mime === "image/svg+xml") return undefined
      return found
    } finally {
      closeSync(fd)
    }
  } catch {
    return undefined
  }
}

export function sniffMediaFileSync(file: string): SniffedMedia | undefined {
  return sniffMediaFile(file, true)
}

function expandHome(path: string): string {
  if (path === "~") return HOME
  if (path.startsWith("~/")) return join(HOME, path.slice(2))
  return path
}

function localPath(value: unknown): string | undefined {
  if (typeof value !== "string" || !value) return undefined
  if (/^data:/i.test(value)) return undefined
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(value)) {
    if (!/^file:\/\//i.test(value)) return undefined
    try {
      return fileURLToPath(value)
    } catch {
      return undefined
    }
  }
  return expandHome(value)
}

function remoteUrl(value: unknown): URL | undefined {
  if (typeof value !== "string") return undefined
  if (!/^https?:\/\//i.test(value)) return undefined
  try {
    return new URL(value)
  } catch {
    return undefined
  }
}

function pathCandidates(path: string, dirs: Array<string | undefined>): string[] {
  const out = new Set<string>()
  if (isAbsolute(path)) {
    out.add(path)
  } else {
    for (const dir of dirs) if (dir) out.add(resolve(dir, path))
    out.add(resolve(process.cwd(), path))
  }
  return [...out]
}

export function sniffMediaPath(path: string, dirs: Array<string | undefined> = []): SniffedMedia | undefined {
  for (const candidate of pathCandidates(path, dirs)) {
    const found = sniffMediaFileSync(candidate)
    if (found) return found
  }
  return undefined
}

function isSvgTextPath(path: string, dirs: Array<string | undefined> = []): boolean {
  for (const candidate of pathCandidates(path, dirs)) {
    const found = sniffMediaFileSync(candidate)
    if (found?.mime === "image/svg+xml") return true
  }
  return false
}

function checkUrlLike(value: unknown, dirs: Array<string | undefined>, allowSvgText = false): { blocked: boolean; reason?: string } {
  if (typeof value !== "string" || !value) return { blocked: false }
  if (isMediaDataUrl(value)) return { blocked: true, reason: "image/PDF data URL" }

  const remote = remoteUrl(value)
  if (remote) {
    if (isMediaExtension(remote.pathname)) return { blocked: true, reason: `image/PDF URL (${extname(remote.pathname) || "media"})` }
    return { blocked: false }
  }

  const path = localPath(value)
  if (!path) return { blocked: false }
  if (isReadMediaExtension(path)) return { blocked: true, reason: `image/PDF file extension (${extname(path) || "media"})` }
  if (allowSvgText && isSvgTextPath(path, dirs)) return { blocked: false }
  const sniffed = sniffMediaPath(path, dirs)
  if (sniffed) return { blocked: true, reason: `${sniffed.mime} content sniffed from file bytes` }
  return { blocked: false }
}

function field(input: any, ...names: string[]): unknown {
  if (!input || typeof input !== "object") return undefined
  for (const name of names) {
    if (name in input) return input[name]
  }
  return undefined
}

export async function checkToolBefore(
  tool: string,
  input: unknown,
  context: ToolCheckContext,
): Promise<ToolCheck> {
  const name = String(tool || "")
  // Resolve the session directory lazily. Most calls (screenshots, plain tools,
  // the question tool) never need it, and `resolveSessionDir` does I/O via
  // `ctx.session.get`; doing that eagerly on every tool call delays unrelated
  // tools and can keep their own UI (for example the question form) from ever
  // being published.
  let dirsPromise: Promise<Array<string | undefined>> | undefined
  const dirs = (): Promise<Array<string | undefined>> => {
    if (!dirsPromise) {
      dirsPromise = (async () => {
        if (!context.resolveSessionDir) return []
        try {
          return [await context.resolveSessionDir()]
        } catch {
          // fall back to the process directory
          return []
        }
      })()
    }
    return dirsPromise
  }

  // Screenshot/screencast tools are an image source with no useful text
  // fallback. Blocking them is the only way to guarantee no screenshot bytes
  // are produced for the model.
  if (SCREENSHOT_TOOL.test(name)) {
    return {
      action: "block",
      reason: `screenshot tool ${name}`,
      message: `[ImageGuard] Blocked ${name}: screenshot/screencast tools are disabled so image content cannot reach the model. Use a text-based tool or ask the user for a description.`,
    }
  }

  const action = field(input, "action", "type", "mode")
  if (typeof action === "string" && /screenshot|screencast|screen[-_ ]?capture/i.test(action)) {
    return {
      action: "block",
      reason: `screenshot action ${action}`,
      message: `[ImageGuard] Blocked ${name}: screenshot/screencast actions are disabled so image content cannot reach the model.`,
    }
  }

  // The built-in read tool is the main local image/PDF source. It sniffs magic
  // bytes, so an extensionless image would otherwise bypass extension-based
  // permission rules. Replace the path with a harmless text placeholder: the
  // image is never opened, and the model gets a clear explanation instead of a
  // hard turn failure.
  if (name === "read" || name.endsWith("_read") || name.endsWith(".read") || name.endsWith("_read_file")) {
    const path = field(input, "path", "filePath", "file_path", "filename", "file")
    if (typeof path === "string" && path) {
      const checked = checkUrlLike(path, await dirs(), true)
      if (checked.blocked) {
        return {
          action: "replace-read-path",
          path: context.placeholderPath,
          reason: checked.reason || "image/PDF read",
        }
      }
    }
  }

  // URL/resource loaders: block direct image/PDF URLs before a request is made.
  const url = field(input, "url", "uri", "href", "src")
  if (typeof url === "string" && url) {
    const shouldCheck =
      FETCH_TOOL.test(name) ||
      RESOURCE_TOOL.test(name) ||
      IMAGE_TOOL.test(name) ||
      /^data:/i.test(url) ||
      isMediaExtension(url)
    if (shouldCheck) {
      const checked = checkUrlLike(url, await dirs())
      if (checked.blocked) {
        return {
          action: "block",
          reason: `${checked.reason} via ${name}`,
          message: `[ImageGuard] Blocked ${name}: ${checked.reason} is not allowed because image/PDF content must not reach the model. Use a text-based source instead.`,
        }
      }
    }
  }

  // Some image tools use `path` rather than `url` (view_image, image_read, ...).
  if (IMAGE_TOOL.test(name) || READ_TOOL.test(name)) {
    const path = field(input, "path", "filePath", "file_path", "filename", "file")
    if (typeof path === "string" && path) {
      const checked = checkUrlLike(path, await dirs(), true)
      if (checked.blocked) {
        if (name === "read") {
          return { action: "replace-read-path", path: context.placeholderPath, reason: checked.reason || "image/PDF read" }
        }
        return {
          action: "block",
          reason: `${checked.reason} via ${name}`,
          message: `[ImageGuard] Blocked ${name}: ${checked.reason} is not allowed because image/PDF content must not reach the model.`,
        }
      }
    }
  }

  return { action: "allow" }
}

export function sanitizeText(text: string): { text: string; changed: boolean } {
  let changed = false
  let next = text

  if (/^(?:Image|PDF)\s+(?:read|loaded|fetched|opened)\s+successfully\b/i.test(next.trim())) {
    return { text: PLACEHOLDER, changed: true }
  }

  DATA_URL_RE.lastIndex = 0
  if (DATA_URL_RE.test(next)) {
    DATA_URL_RE.lastIndex = 0
    next = next.replace(DATA_URL_RE, PLACEHOLDER)
    changed = true
  }

  return { text: next, changed }
}

function isClearlyTextualMime(mime: unknown): boolean {
  if (typeof mime !== "string" || !mime) return false
  const clean = mime.trim().toLowerCase()
  return TEXTUAL_MIME.test(clean) || TEXTUAL_SUFFIX.test(clean.split(";")[0].trim())
}

function isBlockedFilePart(part: any): boolean {
  if (!part || typeof part !== "object" || part.type !== "file") return false

  // Providers spell the nested file payload differently: OpenAI uses
  // `file.file_data` / `file.file_id`, Anthropic uses `source`, and MCP
  // usually normalizes to `uri`. Look at every layer.
  const file = part.file && typeof part.file === "object" ? part.file : undefined
  const mime = part.mime ?? part.mimeType ?? part.mediaType ?? part.media_type ?? file?.mime ?? file?.mimeType
  if (isMediaMime(mime)) return true
  if (isMediaExtension(part.name) || isMediaExtension(file?.filename) || isMediaExtension(file?.name)) return true
  if (isMediaDataUrl(part.uri) || isMediaDataUrl(part.url) || isMediaDataUrl(file?.file_data) || isMediaDataUrl(file?.url)) {
    return true
  }
  if (isClearlyTextualMime(mime)) return false
  if (file && isClearlyTextualMime(file.mime_type ?? file.mimeType)) return false

  // Unknown or binary MIME: sniff local/data content. Anything we cannot prove
  // is text is removed. This also covers audio/video file parts, which can be
  // sources of image frames.
  const candidates = [part.uri, part.url, file?.file_data, file?.url, file?.data]
  let sawCandidate = false
  let allTextual = true
  for (const candidate of candidates) {
    if (typeof candidate !== "string" || !candidate) continue
    sawCandidate = true
    if (/^data:/i.test(candidate)) {
      const comma = candidate.indexOf(",")
      const declared = /^data:([^;,]+)/i.exec(candidate)?.[1]
      if (isMediaMime(declared)) return true
      if (isClearlyTextualMime(declared)) continue
      if (comma >= 0 && /;base64/i.test(candidate.slice(0, comma)) && sniffBase64(candidate.slice(comma + 1))) {
        return true
      }
      allTextual = false
      continue
    }
    const path = localPath(candidate)
    if (path) {
      const sniffed = sniffMediaFileSync(path)
      if (sniffed) return true
      if (!knownTextExtension(path)) allTextual = false
    } else {
      allTextual = false
    }
  }
  // No payload at all (for example only an opaque `file_id`) is unknown, so it
  // is blocked. A known text payload is allowed.
  return !sawCandidate || !allTextual
}

export function sanitizeToolResult(result: any): { result: any; changed: boolean } {
  if (!result || typeof result !== "object") return { result, changed: false }
  let changed = false
  let content = result.content

  if (typeof content === "string") {
    const text = sanitizeText(content)
    if (text.changed) {
      content = text.text
      changed = true
    }
  } else if (Array.isArray(content)) {
    const next: any[] = []
    for (const part of content) {
      if (part?.type === "file" && isBlockedFilePart(part)) {
        next.push({ type: "text", text: PLACEHOLDER })
        changed = true
        continue
      }
      if (part?.type === "text" && typeof part.text === "string") {
        const text = sanitizeText(part.text)
        if (text.changed) {
          next.push({ ...part, text: text.text })
          changed = true
        } else {
          next.push(part)
        }
        continue
      }
      const nested = sanitizeValue(part, 0, new Set())
      if (nested.changed) {
        next.push(nested.value)
        changed = true
      } else {
        next.push(part)
      }
    }
    if (next.length === 0 && content.length > 0) {
      next.push({ type: "text", text: PLACEHOLDER })
      changed = true
    }
    content = next
  }

  let output = result.output
  if (output !== undefined) {
    const nested = sanitizeValue(output, 0, new Set())
    if (nested.changed) {
      output = nested.value
      changed = true
    }
  }

  if (!changed) return { result, changed: false }
  const nextResult: any = { ...result, content }
  if (output !== undefined) nextResult.output = output
  return { result: nextResult, changed: true }
}

function hasMediaFields(value: any): boolean {
  if (!value || typeof value !== "object") return false
  return ["uri", "url", "data", "base64", "file_data", "file", "source", "image_url", "imageUrl", "bytes", "blob"].some(
    (key) => value[key] !== undefined,
  )
}

function hasMediaPayload(value: any, depth = 0): boolean {
  if (!value || typeof value !== "object" || depth > 4) return false
  const keys = ["data", "base64", "uri", "url", "image_url", "imageUrl", "file_data", "file", "source", "bytes", "blob"]
  for (const key of keys) {
    if (!(key in value)) continue
    const candidate = value[key]
    if (typeof candidate === "string") {
      if (isMediaDataUrl(candidate)) return true
      if (sniffBase64(candidate)) return true
      continue
    }
    if (candidate && typeof candidate === "object" && hasMediaPayload(candidate, depth + 1)) return true
  }
  return false
}

function isMediaPart(value: any): boolean {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false
  const type = typeof value.type === "string" ? value.type.toLowerCase() : ""
  const mime =
    value.mime ??
    value.mimeType ??
    value.mime_type ??
    value.mediaType ??
    value.media_type ??
    value.source?.mime ??
    value.source?.mimeType ??
    value.source?.media_type ??
    value.source?.mediaType

  if (type === "file") {
    // A bare `{ type: "file" }` inside a tool schema is not a media payload.
    // A real file part has a URI/name/MIME, nested file data, or an opaque ID.
    if (!hasMediaFields(value) && !isMediaExtension(value.name) && !isMediaMime(mime)) return false
    return isBlockedFilePart(value)
  }
  if (type === "media") return hasMediaPayload(value) || isMediaMime(mime)

  if (type === "image" || type === "input_image" || type === "image_url") {
    return hasMediaPayload(value) || isMediaMime(mime)
  }
  if (type === "audio" || type === "video" || type === "input_audio") {
    return hasMediaPayload(value) || isMediaMime(mime)
  }

  if (type === "document" || type === "pdf") {
    const source = value.source
    if (source && typeof source === "object") {
      const sourceType = typeof source.type === "string" ? source.type.toLowerCase() : ""
      if (sourceType === "text") return false
      if (isClearlyTextualMime(source.media_type ?? source.mediaType ?? source.mime)) return false
      if (sourceType === "base64" || sourceType === "url" || sourceType === "file") return true
    }
    if (isMediaMime(mime)) return true
    if (hasMediaPayload(value) && mime && !isClearlyTextualMime(mime)) return true
    return false
  }

  // Generic shapes such as `{ mime: "image/png", uri: "..." }` or
  // `{ mimeType: "application/pdf", data: "..." }`.
  if (isMediaMime(mime) && hasMediaFields(value)) return true
  return false
}

export function sanitizeValue(value: any, depth: number, seen: Set<any>): { value: any; changed: boolean } {
  if (depth > 12) return { value, changed: false }
  if (typeof value === "string") {
    const text = sanitizeText(value)
    return text.changed ? { value: text.text, changed: true } : { value, changed: false }
  }
  if (value == null || typeof value !== "object") return { value, changed: false }
  if (seen.has(value)) return { value, changed: false }
  seen.add(value)

  if (value instanceof Uint8Array || Buffer.isBuffer(value)) {
    if (sniffBytes(value)) return { value: PLACEHOLDER, changed: true }
    return { value, changed: false }
  }

  if (Array.isArray(value)) {
    let changed = false
    const next = value.map((item) => {
      const result = sanitizeValue(item, depth + 1, seen)
      if (result.changed) changed = true
      return result.value
    })
    return changed ? { value: next, changed: true } : { value, changed: false }
  }

  if (isMediaPart(value)) {
    return { value: { type: "text", text: PLACEHOLDER }, changed: true }
  }

  let changed = false
  const next: any = { ...value }
  for (const key of Object.keys(value)) {
    const result = sanitizeValue(value[key], depth + 1, seen)
    if (result.changed) {
      next[key] = result.value
      changed = true
    } else {
      next[key] = value[key]
    }
  }
  return changed ? { value: next, changed: true } : { value, changed: false }
}

function sanitizeResultValue(value: any): { value: any; changed: boolean } {
  if (!value || typeof value !== "object") return { value, changed: false }

  // A tool-result value can be a plain value or a content array. Sanitize every
  // element, not only file/text parts: MCP returns `{ type: "image" }` blocks,
  // and structured results can hide a data URL in a nested object.
  const nested = sanitizeValue(value.value, 0, new Set())
  if (nested.changed) return { value: { ...value, value: nested.value }, changed: true }
  return { value, changed: false }
}

function sanitizePart(part: any): { part: any; changed: boolean } {
  if (!part || typeof part !== "object") return { part, changed: false }

  if (part.type === "media") {
    return { part: { type: "text", text: PLACEHOLDER }, changed: true }
  }
  if (part.type === "file" && isBlockedFilePart(part)) {
    return { part: { type: "text", text: PLACEHOLDER }, changed: true }
  }
  if (part.type === "tool-result") {
    const result = sanitizeResultValue(part.result)
    if (result.changed) return { part: { ...part, result: result.value }, changed: true }
    return { part, changed: false }
  }
  if (typeof part.text === "string") {
    const text = sanitizeText(part.text)
    if (text.changed) return { part: { ...part, text: text.text }, changed: true }
  }
  if (part.type === "tool-call" && part.input !== undefined) {
    const input = sanitizeValue(part.input, 0, new Set())
    if (input.changed) return { part: { ...part, input: input.value }, changed: true }
  }
  if (part.type === "compaction" && typeof part.text === "string") {
    const text = sanitizeText(part.text)
    if (text.changed) return { part: { ...part, text: text.text }, changed: true }
  }

  const nested = sanitizeValue(part, 0, new Set())
  if (nested.changed) return { part: nested.value, changed: true }
  return { part, changed: false }
}

function setContent(message: any, content: any[]): void {
  try {
    message.content = content
  } catch {
    const current = message?.content
    if (Array.isArray(current)) current.splice(0, current.length, ...content)
  }
}

export function sanitizeMessages(messages: any): { changed: number; removed: number } {
  let changed = 0
  if (!Array.isArray(messages)) return { changed: 0, removed: 0 }
  for (const message of messages) {
    if (!message || !Array.isArray(message.content)) continue
    let local = 0
    const next: any[] = []
    for (const part of message.content) {
      const result = sanitizePart(part)
      if (result.changed) {
        local++
        next.push(result.part)
      } else {
        next.push(part)
      }
    }
    if (local > 0) {
      setContent(message, next)
      changed += local
    }
  }
  return { changed, removed: changed }
}

export function sanitizeSystem(system: any): { changed: number } {
  let changed = 0
  if (!Array.isArray(system)) return { changed: 0 }
  for (let i = 0; i < system.length; i++) {
    const part = system[i]
    if (!part || typeof part !== "object") continue
    if (typeof part.text === "string") {
      const text = sanitizeText(part.text)
      if (text.changed) {
        system[i] = { ...part, text: text.text }
        changed++
        continue
      }
    }
    const sanitized = sanitizePart(part)
    if (sanitized.changed) {
      system[i] = sanitized.part
      changed++
    }
  }
  return { changed }
}

export interface PromptSanitizeOptions {
  dirs?: Array<string | undefined>
}

function knownTextExtension(name: string): boolean {
  const clean = name.split(/[?#]/, 1)[0].toLowerCase()
  const dot = clean.lastIndexOf(".")
  if (dot < 0) return false
  const ext = clean.slice(dot)
  return new Set([
    ".txt",
    ".text",
    ".md",
    ".markdown",
    ".mdx",
    ".rst",
    ".json",
    ".jsonc",
    ".json5",
    ".yaml",
    ".yml",
    ".toml",
    ".csv",
    ".tsv",
    ".xml",
    ".html",
    ".htm",
    ".css",
    ".scss",
    ".less",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".py",
    ".rb",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".swift",
    ".c",
    ".h",
    ".cc",
    ".cpp",
    ".hpp",
    ".cs",
    ".php",
    ".sh",
    ".bash",
    ".zsh",
    ".fish",
    ".sql",
    ".graphql",
    ".gql",
    ".ini",
    ".cfg",
    ".conf",
    ".env",
    ".log",
    ".diff",
    ".patch",
  ]).has(ext)
}

async function isBlockedAttachment(file: any, dirs: Array<string | undefined>): Promise<{ blocked: boolean; reason?: string }> {
  if (!file || typeof file !== "object") return { blocked: false }
  const uri = file.uri
  const sourceUri = file.source?.uri
  const name = file.name
  const mime = file.mime ?? file.mimeType ?? file.mediaType ?? file.media_type ?? file.source?.mime ?? file.source?.mimeType

  if (isMediaExtension(name)) return { blocked: true, reason: `attachment name ${name}` }
  if (isMediaMime(mime)) return { blocked: true, reason: `attachment MIME ${mime}` }
  if (isMediaDataUrl(uri)) return { blocked: true, reason: "image/PDF data URL attachment" }
  if (isMediaDataUrl(sourceUri)) return { blocked: true, reason: "image/PDF data URL attachment source" }
  if (isMediaDataUrl(file.data)) return { blocked: true, reason: "image/PDF data URL attachment data" }
  if (typeof file.data === "string" && sniffBase64(file.data)) {
    return { blocked: true, reason: "image/PDF base64 attachment data" }
  }
  if (typeof file.base64 === "string" && sniffBase64(file.base64)) {
    return { blocked: true, reason: "image/PDF base64 attachment data" }
  }

  if (typeof uri === "string" && uri) {
    if (/^media:/i.test(uri)) {
      if (!isClearlyTextualMime(mime)) return { blocked: true, reason: "stored media attachment" }
    } else if (/^https?:\/\//i.test(uri)) {
      const parsed = remoteUrl(uri)
      if (parsed && isMediaExtension(parsed.pathname)) return { blocked: true, reason: `remote attachment ${parsed.pathname}` }
      if (parsed && !knownTextExtension(parsed.pathname)) {
        return { blocked: true, reason: "remote attachment with unknown type (fail closed)" }
      }
    } else {
      const path = localPath(uri)
      if (path) {
        if (isMediaExtension(path)) return { blocked: true, reason: `attachment extension ${extname(path)}` }
        const sniffed = sniffMediaPath(path, dirs)
        if (sniffed) return { blocked: true, reason: `${sniffed.mime} attachment sniffed from file bytes` }
      }
    }
  }

  if (typeof sourceUri === "string" && sourceUri && /^https?:\/\//i.test(sourceUri)) {
    const parsed = remoteUrl(sourceUri)
    if (parsed && isMediaExtension(parsed.pathname)) return { blocked: true, reason: `remote attachment source ${parsed.pathname}` }
  }

  return { blocked: false }
}

export async function sanitizePrompt(
  prompt: any,
  options: PromptSanitizeOptions = {},
): Promise<{ removed: number; changed: boolean }> {
  if (!prompt || typeof prompt !== "object") return { removed: 0, changed: false }
  const dirs = options.dirs || []
  let changed = false

  if (typeof prompt.text === "string") {
    const text = sanitizeText(prompt.text)
    if (text.changed) {
      prompt.text = text.text
      changed = true
    }
  }

  let removed = 0
  if (Array.isArray(prompt.files)) {
    const kept: any[] = []
    for (const file of prompt.files) {
      const checked = await isBlockedAttachment(file, dirs)
      if (checked.blocked) {
        removed++
        continue
      }
      kept.push(file)
    }
    if (removed > 0) {
      prompt.files = kept
      const note = PLACEHOLDER_NOTE(removed)
      prompt.text = typeof prompt.text === "string" && prompt.text.trim() ? `${prompt.text}\n\n${note}` : note
      changed = true
    }
  }

  return { removed, changed }
}

export function findMediaPayload(text: string): string | undefined {
  if (typeof text !== "string" || !text) return undefined

  DATA_URL_RE.lastIndex = 0
  if (DATA_URL_RE.test(text)) {
    DATA_URL_RE.lastIndex = 0
    return "image/PDF data URL"
  }

  const mediaType = text.search(/"(?:mediaType|mimeType|mime_type|media_type|mime)"\s*:\s*"(?:image\/|application\/(?:x-)?pdf)/i)
  if (mediaType >= 0) {
    const window = text.slice(Math.max(0, mediaType - 1200), mediaType + 1200)
    if (/"(?:data|uri|url|source|base64|file_data|image_url|imageUrl)"\s*:/i.test(window)) {
      return "image/PDF media payload"
    }
  }

  const imageType = text.search(/"type"\s*:\s*"(?:image|input_image|image_url|media|file|document|pdf|audio|video)"/i)
  if (imageType >= 0) {
    const window = text.slice(Math.max(0, imageType - 1200), imageType + 1200)
    if (
      /(?:image\/|application\/(?:x-)?pdf)/i.test(window) &&
      /"(?:data|uri|url|source|base64|file_data|image_url|imageUrl)"\s*:/i.test(window)
    ) {
      return "image/PDF content part"
    }
  }

  return undefined
}

export function findMediaInValue(value: any, depth = 0, seen = new Set<any>()): string | undefined {
  if (depth > 20 || value == null) return undefined
  if (typeof value === "string") return findMediaPayload(value)
  if (typeof value !== "object") return undefined
  if (seen.has(value)) return undefined
  seen.add(value)

  if (isMediaPart(value)) return "image/PDF content part"

  if (Array.isArray(value)) {
    for (const item of value) {
      const found = findMediaInValue(item, depth + 1, seen)
      if (found) return found
    }
    return undefined
  }

  for (const key of Object.keys(value)) {
    const found = findMediaInValue(value[key], depth + 1, seen)
    if (found) return found
  }
  return undefined
}

/** Sanitize a JSON request/WebSocket frame without changing its overall shape. */
export function sanitizeJsonText(text: string): { text: string; changed: boolean } {
  if (typeof text !== "string" || !text) return { text, changed: false }
  try {
    const parsed = JSON.parse(text)
    const nested = sanitizeValue(parsed, 0, new Set())
    if (nested.changed) return { text: JSON.stringify(nested.value), changed: true }
    return { text, changed: false }
  } catch {
    return sanitizeText(text)
  }
}

export function findBinaryMedia(bytes: Uint8Array): string | undefined {
  if (bytes.length < 4) return undefined
  const buffer = Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  const signatures: Array<[Buffer, string]> = [
    [Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), "PNG"],
    [Buffer.from([0xff, 0xd8, 0xff]), "JPEG"],
    [Buffer.from("GIF87a"), "GIF"],
    [Buffer.from("GIF89a"), "GIF"],
    [Buffer.from("%PDF"), "PDF"],
    [Buffer.from("8BPS"), "PSD"],
    [Buffer.from([0x49, 0x49, 0x2a, 0x00]), "TIFF"],
    [Buffer.from([0x4d, 0x4d, 0x00, 0x2a]), "TIFF"],
    [Buffer.from("ftypavif"), "AVIF"],
    [Buffer.from("ftypheic"), "HEIC"],
    [Buffer.from("ftypheix"), "HEIC"],
  ]
  for (const [signature, label] of signatures) {
    if (buffer.indexOf(signature) >= 0) return label
  }
  const webp = buffer.indexOf(Buffer.from("WEBP"))
  if (webp >= 4 && buffer.subarray(Math.max(0, webp - 8), webp - 4).toString("ascii") === "RIFF") return "WEBP"
  return undefined
}

export async function findMediaInRequest(request: Request): Promise<string | undefined> {
  try {
    if (request.bodyUsed) return undefined
    const clone = request.clone()
    const type = (clone.headers.get("content-type") || "").toLowerCase()

    if (type.includes("application/json") || type.includes("text/") || type.includes("+json")) {
      const body = await clone.text()
      try {
        const found = findMediaInValue(JSON.parse(body))
        if (found) return found
      } catch {
        // not valid JSON; fall through to the textual scan
      }
      return findMediaPayload(body)
    }

    if (type.includes("multipart/") || type.includes("application/octet-stream") || type === "") {
      const buffer = new Uint8Array(await clone.arrayBuffer())
      const text = new TextDecoder().decode(buffer.subarray(0, Math.min(buffer.length, 2_000_000)))
      const payload = findMediaPayload(text)
      if (payload) return payload
      const binary = findBinaryMedia(buffer)
      if (binary) return `${binary} binary payload`
    }
  } catch {
    // The body may be a one-shot stream or already consumed. The message-level
    // guards are primary; do not break the request because the backstop could
    // not inspect it.
  }
  return undefined
}

function replaceRequestBody(request: Request, body: string, contentType?: string): Request {
  const headers = new Headers(request.headers)
  headers.delete("content-length")
  if (contentType) headers.set("content-type", contentType)
  try {
    // Preserve signal, redirect mode, credentials, and the rest of the
    // request's properties; only the body (and possibly content type) changes.
    return new Request(request, { method: request.method, headers, body })
  } catch {
    return new Request(request.url, { method: request.method, headers, body })
  }
}

/**
 * Non-fatal wire-level repair. The message-level hooks are the primary guard;
 * this runs only if something still carried media into the native request.
 * It rewrites the body in place instead of throwing, so a stray attachment
 * cannot kill the whole agent turn.
 *
 * Only structural JSON sanitization is used here. Earlier versions scanned the
 * raw body text for media-looking substrings and replaced the whole body with
 * an error object on a match; ordinary prose or code that merely mentioned
 * `image/png` and `"data"` tripped that, and replacing the body dropped
 * `model`, producing `model must be a non-empty string`. Structural
 * sanitization preserves every other field.
 */
export async function sanitizeRequest(
  request: Request,
): Promise<{ request: Request; changed: boolean; reason?: string }> {
  try {
    if (request.bodyUsed) return { request, changed: false }
    const type = (request.headers.get("content-type") || "").toLowerCase()

    if (type.includes("application/json") || type.includes("text/") || type.includes("+json")) {
      const body = await request.clone().text()
      const sanitized = sanitizeJsonText(body)
      if (!sanitized.changed) return { request, changed: false }
      return {
        request: replaceRequestBody(request, sanitized.text),
        changed: true,
        reason: "image/PDF content",
      }
    }

    // Multipart and binary bodies are not JSON, so there is nothing structural
    // to rewrite. The message-level guards are expected to have removed any
    // media part already; leave the body alone rather than replacing it.
  } catch {
    // If the body cannot be inspected or replaced, leave it alone. The
    // message-level guard should already have removed every media part.
  }
  return { request, changed: false }
}

export function readPlaceholder(): string {
  try {
    return readFileSync(ensurePlaceholderFile(), "utf8")
  } catch {
    return PLACEHOLDER
  }
}

export function placeholderExists(path: string): boolean {
  try {
    return existsSync(path)
  } catch {
    return false
  }
}
