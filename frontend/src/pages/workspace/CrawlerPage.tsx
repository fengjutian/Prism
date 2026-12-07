import {CrawlerPanel} from "../../features/crawler/CrawlerPanel";
import {useUi} from "../../stores/ui";

/** 网页爬虫：任务由后端调用 scripts/crawl_site.py 执行，页面只负责参数与结果。 */
export function CrawlerPage() {
  const handleError = useUi((state) => state.handle);
  return <CrawlerPanel onError={handleError} />;
}
