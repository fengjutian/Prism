const fs=require("fs");
const p="D:/github/open-agent-os/frontend/src/client/config.test.ts";
let t=fs.readFileSync(p,"utf8").replace(/\r\n/g,"\n");
t=t.replace("  DEFAULT_API_BASE, SERVER_CHANGED_EVENT, SERVER_STORAGE_KEY, getApiBase,",
            "  DEFAULT_API_BASE, SERVER_CHANGED_EVENT, SERVER_STORAGE_KEY, WEB_API_BASE, getApiBase,");
t=t.replace(`  it("默认使用本地 Agent Core", () => {
    expect(getApiBase()).toBe(DEFAULT_API_BASE);
  });`,
`  it("浏览器默认走同源 /api，桌面端才用本地绝对地址", () => {
    expect(getApiBase()).toBe(WEB_API_BASE);
    expect(DEFAULT_API_BASE).toBe("http://localhost:8000/api/v1");
  });`);
t=t.replace(`    setApiBase("http://example.test");
    resetApiBase();
    expect(localStorage.getItem(SERVER_STORAGE_KEY)).toBeNull();
    expect(getApiBase()).toBe(DEFAULT_API_BASE);`,
`    setApiBase("http://example.test");
    resetApiBase();
    expect(localStorage.getItem(SERVER_STORAGE_KEY)).toBeNull();
    expect(getApiBase()).toBe(WEB_API_BASE);`);
fs.writeFileSync(p,t,"utf8");
console.log("config tests updated");
