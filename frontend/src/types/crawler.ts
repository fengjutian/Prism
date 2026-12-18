export type CrawlJobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

/** 网页爬虫任务：抓取本身由 scripts/crawl_site.py 执行，后端只记录参数与状态。 */
export interface CrawlJob {
  id: string;
  status: string;
  seed_urls: string[];
  max_depth: number;
  max_pages: number;
  delay_seconds: number;
  same_origin: boolean;
  respect_robots: boolean;
  output_dir: string;
  saved_count: number;
  failed_count: number;
  skipped_count: number;
  returncode: number | null;
  error: string;
  created_by: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface CrawlFile {
  path: string;
  size: number;
  modified_at: string;
}

/** manifest 里的一条页面记录：查看任务时用它说明每页的保存 / 跳过 / 失败原因。 */
export interface CrawlPage {
  url: string;
  final_url: string;
  status: string;
  title: string;
  http_status: number;
  error: string;
  depth: number;
  html_path: string;
  text_path: string;
}

export interface CrawlJobDetail extends CrawlJob {
  log_tail: string;
  files: CrawlFile[];
  pages: CrawlPage[];
}
