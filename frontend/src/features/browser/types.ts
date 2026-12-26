import type {BrowserSession} from "../../types";

export type BrowserEnvironment = {
  profile: string;
  agent_id: string | null;
  name: string | null;
  saved: boolean;
  cookies: boolean;
};

export type BrowserHistoryEntry = {
  profile: string;
  started_at: number;
  ended_at: number;
  actions: {at: number; action: string}[];
  last_screenshot: BrowserSession["last_screenshot"];
};

export type BrowserManagement = {
  enabled: boolean;
  writable: boolean;
  ready: boolean;
  headless: boolean;
  limit: number;
  timeout: number;
  chrome: string;
  hosts: string[];
  environments: BrowserEnvironment[];
  history: BrowserHistoryEntry[];
};

export type BrowserPreviewTarget = {id: string; path: string};
