/** Adapted from Octop 3935f843. Copyright (c) 2026 Octop.
 * See docs/features/conversations/chat-slash-commands.md for the MIT license.
 */
const SLASH_COMMAND_RE = /^\/(?:[a-zA-Z][\w-]*(?:\s[\s\S]*)?)?$/;
const SLASH_NAME_RE = /^\/(?:[a-zA-Z][\w-]*)?$/;

export function isSlashCommandText(text: string): boolean {
  return SLASH_COMMAND_RE.test(text);
}

export function isSlashNamePrefix(text: string): boolean {
  return SLASH_NAME_RE.test(text);
}
