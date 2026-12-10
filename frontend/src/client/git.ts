import type {GitCommit, GitDiff, GitRepository, GitRoots, GitStatus} from "../types";
import {request} from "./transport";

export const gitApi = {
  /** git：平台划定范围内的仓库操作。没划范围时服务端返回 422。 */
  gitRepositories: () => request<{repositories: GitRepository[]; total: number}>("/git/repositories"),
  gitStatus: (repo: string) => request<GitStatus>(`/git/status?repo=${encodeURIComponent(repo)}`),
  gitDiff: (repo: string, path: string, staged = false) =>
    request<GitDiff>(
      `/git/diff?repo=${encodeURIComponent(repo)}&path=${encodeURIComponent(path)}&staged=${staged}`,
    ),
  gitLog: (repo: string, limit = 20) =>
    request<{repo: string; commits: GitCommit[]; total: number}>(
      `/git/log?repo=${encodeURIComponent(repo)}&limit=${limit}`,
    ),
  gitStage: (repo: string, paths: string[]) =>
    request<{repo: string; paths: string[]}>(`/git/stage`, {
      method: "POST",
      body: JSON.stringify({repo, paths}),
    }),
  gitUnstage: (repo: string, paths: string[]) =>
    request<{repo: string; paths: string[]}>(`/git/unstage`, {
      method: "POST",
      body: JSON.stringify({repo, paths}),
    }),
  gitCommit: (repo: string, message: string, includeUnstaged = false) =>
    request<{repo: string; commit: string}>(`/git/commit`, {
      method: "POST",
      body: JSON.stringify({repo, message, include_unstaged: includeUnstaged}),
    }),
  /** git 允许的仓库目录（平台超管）：`.env` 条目 + 界面添加的条目。 */
  gitRoots: () => request<GitRoots>("/git/roots"),
  setGitRoots: (paths: string[]) =>
    request<GitRoots>("/git/roots", {
      method: "PUT",
      body: JSON.stringify({paths}),
    }),
};
