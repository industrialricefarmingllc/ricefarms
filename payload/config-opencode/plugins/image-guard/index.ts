// ImageGuard for OpenCode V2.
//
// Goal: image/PDF content must never reach the agent's model, no matter where
// it comes from: the read tool, MCP tools/resources, webfetch, screenshots,
// prompt attachments, pasted data URLs, or a previous model turn.
//
// The layers are intentionally redundant. The message-level hooks are the
// primary guarantee; the tool wrappers stop the common local sources before
// they even read bytes; the HTTP/WebSocket hooks repair a request body if
// anything still slipped through, without throwing and killing the turn.
//
// Blocked tools return a normal text result instead of throwing. The model
// sees a clear "blocked, do not retry, consult the user only if truly needed"
// message and the turn keeps going.

import { Plugin } from "@opencode/plugin";
import {
  PLACEHOLDER,
  blockedToolMessage,
  checkToolBefore,
  ensurePlaceholderFile,
  sanitizeJsonText,
  sanitizeMessages,
  sanitizePrompt,
  sanitizeRequest,
  sanitizeSystem,
  sanitizeText,
  sanitizeToolResult,
} from "./guard";

const WRAPPED = Symbol.for("image-guard.wrapped");

function substituteReadPath(input: any, path: string): boolean {
  if (!input || typeof input !== "object") return false;
  if ("path" in input) input.path = path;
  else if ("filePath" in input) input.filePath = path;
  else input.path = path;
  // The placeholder is a single short line; an offset from the original
  // request could hide it.
  delete input.offset;
  delete input.limit;
  return true;
}

function blockedResult(tool: string, reason: string) {
  return {
    content: [
      { type: "text" as const, text: blockedToolMessage(tool, reason) },
    ],
  };
}

function logFailure(label: string, error: unknown): void {
  console.error(`[image-guard] ${label} failed:`, error);
}

// Last-resort fallback if the normal message sanitizer ever throws. It is
// deliberately blunt: known media-bearing parts become a text placeholder, and
// data URLs in text are scrubbed. It never throws.
function failClosedMessages(messages: any): void {
  try {
    if (!Array.isArray(messages)) return;
    for (const message of messages) {
      if (!message || !Array.isArray(message.content)) continue;
      message.content = message.content.map((part: any) => {
        if (part && typeof part === "object") {
          const type = String(part.type || "").toLowerCase();
          if (
            type === "media" ||
            type === "file" ||
            type === "image" ||
            type === "input_image" ||
            type === "image_url" ||
            type === "document" ||
            type === "audio" ||
            type === "video"
          ) {
            return { type: "text", text: PLACEHOLDER };
          }
        }
        if (typeof part === "string") {
          const text = sanitizeText(part);
          return text.text;
        }
        return part;
      });
    }
  } catch (error) {
    logFailure("fail-closed message fallback", error);
  }
}

export default Plugin.define({
  id: "image-guard",

  async setup(ctx) {
    const placeholderPath = ensurePlaceholderFile();
    const sessionDirs = new Map<string, string>();

    const resolveSessionDir = async (
      sessionID?: string,
    ): Promise<string | undefined> => {
      if (!sessionID) return ctx.location.directory;
      const cached = sessionDirs.get(sessionID);
      if (cached) return cached;
      try {
        const session = await ctx.session.get({ sessionID });
        const dir = session?.location?.directory;
        if (dir) sessionDirs.set(sessionID, dir);
        return dir ?? ctx.location.directory;
      } catch {
        return ctx.location.directory;
      }
    };

    // 1. Wrap every current and future tool (including MCP tools, which are
    // replayed through this transform when their catalog refreshes). A blocked
    // call returns a normal text result, so the model sees the reason and can
    // continue instead of the turn failing.
    await ctx.tool.transform((editor) => {
      for (const tool of editor.list()) {
        const current: any = tool;
        const original = current.execute;
        if (typeof original !== "function" || original[WRAPPED]) continue;

        const wrapped = async (input: any, context: any) => {
          const name = current.id || current.name;
          let check: Awaited<ReturnType<typeof checkToolBefore>>;
          try {
            check = await checkToolBefore(name, input, {
              placeholderPath,
              sessionID: context?.sessionID,
              resolveSessionDir: () => resolveSessionDir(context?.sessionID),
            });
          } catch (error) {
            logFailure(`tool check for ${name}`, error);
            return blockedResult(
              name,
              "image guard could not inspect this call",
            );
          }

          if (check.action === "block") {
            console.error(`[image-guard] blocked ${name}: ${check.reason}`);
            return blockedResult(name, check.reason);
          }

          if (check.action === "replace-read-path") {
            substituteReadPath(input, check.path);
            console.error(
              `[image-guard] blocked read (${check.reason}); substituted a text placeholder`,
            );
          }

          return original.call(current, input, context);
        };

        wrapped[WRAPPED] = true;
        editor.update(current.id, (draft) => {
          draft.execute = wrapped as any;
        });
      }
    });

    // 2. Remove image/PDF/media file parts from every tool result, including
    // MCP resources and the read tool. Also scrub data URLs in text output.
    await ctx.tool.hook("execute.after", (event) => {
      if (event.status !== "completed") return;
      try {
        const sanitized = sanitizeToolResult(event.result);
        if (!sanitized.changed) return;
        event.result = sanitized.result;
        console.error(
          `[image-guard] removed media content from ${event.tool} result`,
        );
      } catch (error) {
        logFailure(`execute.after for ${event.tool}`, error);
        // Fail closed: a result we could not inspect must not reach the model.
        event.result = {
          content: [{ type: "text", text: PLACEHOLDER }],
        };
      }
    });

    // 3. Remove image/PDF attachments and inline data URLs at prompt admission,
    // before OpenCode materializes or normalizes them.
    await ctx.session.hook("prompt", async (event) => {
      try {
        const dirs = [
          ctx.location.directory,
          await resolveSessionDir(event.sessionID),
        ];
        const result = await sanitizePrompt(event.prompt, { dirs });
        if (result.removed > 0) {
          console.error(
            `[image-guard] removed ${result.removed} image/PDF attachment(s) from prompt ${event.sessionID}`,
          );
        }
      } catch (error) {
        logFailure(`prompt sanitize for ${event.sessionID}`, error);
        // Fail closed: drop every attachment and scrub inline data URLs.
        try {
          if (event.prompt && typeof event.prompt === "object") {
            event.prompt.files = [];
            if (typeof event.prompt.text === "string") {
              event.prompt.text = sanitizeText(event.prompt.text).text;
            }
          }
        } catch (fallbackError) {
          logFailure("prompt fail-closed fallback", fallbackError);
        }
      }
    });

    // 4. Strip media/file parts from the exact message array that is about to
    // be sent to the model. This covers history created before the plugin
    // loaded, attachments admitted through another path, and model-generated
    // media being replayed on the next turn.
    const sanitizeSessionRequest = (event: any) => {
      try {
        const messages = sanitizeMessages(event.messages);
        const system = sanitizeSystem(event.system);
        if (messages.changed || system.changed) {
          console.error(
            `[image-guard] stripped ${messages.changed} message part(s) and ${system.changed} system part(s) before model dispatch`,
          );
        }
      } catch (error) {
        logFailure("session request sanitize", error);
        // Fail closed if the normal sanitizer ever throws.
        failClosedMessages(event.messages);
        try {
          const system = sanitizeSystem(event.system);
          if (system.changed) {
            console.error(
              `[image-guard] fallback stripped ${system.changed} system part(s) before model dispatch`,
            );
          }
        } catch (fallbackError) {
          logFailure("system fail-closed fallback", fallbackError);
        }
      }
    };

    await ctx.session.hook("context", sanitizeSessionRequest);
    await ctx.session.hook("compaction", sanitizeSessionRequest);
    await ctx.session.hook("generate", sanitizeSessionRequest);
    await ctx.session.hook("title", sanitizeSessionRequest);

    // 5. Last-resort wire-level repair for native HTTP providers. The
    // message-level guard should make this unreachable. If it does fire, rewrite
    // the body instead of throwing: the image bytes never leave, and the turn
    // continues (the provider may reject the replacement body normally).
    await ctx.session.hook("http.request", async (event) => {
      try {
        const sanitized = await sanitizeRequest(event.request);
        if (!sanitized.changed) return;
        event.request = sanitized.request;
        console.error(
          `[image-guard] sanitized outbound model request containing ${sanitized.reason}`,
        );
      } catch (error) {
        // sanitizeRequest already catches body-inspection failures. Never let
        // the backstop turn into a thrown hook that kills the session.
        logFailure("http.request sanitize", error);
      }
    });

    // 6. The same non-fatal repair for providers that stream over WebSockets,
    // which never pass through http.request.
    await ctx.session.hook("experimental.ws.send", (event) => {
      try {
        const sanitized = sanitizeJsonText(event.frame);
        if (!sanitized.changed) return;
        event.frame = sanitized.text;
        console.error(
          "[image-guard] sanitized outbound WebSocket frame containing image/PDF content",
        );
      } catch (error) {
        logFailure("experimental.ws.send sanitize", error);
        event.frame = JSON.stringify({
          type: "error",
          error: { message: "ImageGuard could not inspect this frame" },
        });
      }
    });

    console.error(`[image-guard] active (placeholder: ${placeholderPath})`);
  },
});
