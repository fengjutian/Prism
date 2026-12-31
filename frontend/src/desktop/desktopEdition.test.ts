import {afterEach, expect, it, vi} from "vitest";
import {SERVER_STORAGE_KEY} from "../client/config";
import {shouldPromptForServer} from "./runtime";

afterEach(() => {
  vi.unstubAllEnvs();
  localStorage.removeItem(SERVER_STORAGE_KEY);
});

it("prompts only unconfigured lightweight clients", () => {
  vi.stubEnv("VITE_API_BASE_URL", "");
  expect(shouldPromptForServer({standalone: true})).toBe(false);
  expect(shouldPromptForServer({standalone: false})).toBe(true);
  localStorage.setItem(SERVER_STORAGE_KEY, "https://example.org/api/v1");
  expect(shouldPromptForServer({standalone: false})).toBe(false);
});

it("uses a provisioned server without prompting", () => {
  vi.stubEnv("VITE_API_BASE_URL", "http://localhost:8011");
  expect(shouldPromptForServer({standalone: false})).toBe(false);
});
