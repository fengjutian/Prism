import {beforeEach,describe,expect,it,vi} from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
import {MemoryRouter} from "react-router-dom";
import {PreferencesProvider} from "../preferences/Preferences";
import {SettingsPage} from "./SettingsPage";

/**
 * 设置页的四个分栏以前全堆在一张网格里，改完之后最容易坏的不是样式而是结构：
 * provider 少一层、tab key 拼错、URL 参数不生效，都会在真实窗口里才暴露。
 * 这里直接渲染一次，把「四个分栏都在、默认栏是连接、URL 能定位到某一栏」钉住。
 */

function renderAt(url:string):string{
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={[url]}>
      <PreferencesProvider><SettingsPage/></PreferencesProvider>
    </MemoryRouter>,
  );
}

beforeEach(()=>{
  localStorage.clear();
  sessionStorage.clear();
  // jsdom 没有 matchMedia；主题先固定成 light，避免走 prefers-color-scheme 分支。
  localStorage.setItem("agent-platform.theme","light");
  vi.stubGlobal("matchMedia",()=>({
    matches:false, addEventListener:()=>undefined, removeEventListener:()=>undefined,
  }));
});

describe("设置页的分栏",()=>{
  it("四个分栏的内容都在同一页里，切栏不丢内容",()=>{
    const html=renderAt("/settings");
    for(const title of ["服务器连接","外观与语言","快捷键","Agent Platform Desktop"]){
      expect(html).toContain(title);
    }
  });

  it("默认停在「连接」，不会一进来就落在空栏上",()=>{
    const html=renderAt("/settings");
    expect(html).toContain('id="tab-connection" aria-selected="true"');
  });

  it("URL 里的 tab 决定初始分栏",()=>{
    expect(renderAt("/settings?tab=appearance")).toContain('id="tab-appearance" aria-selected="true"');
    expect(renderAt("/settings?tab=about")).toContain('id="tab-about" aria-selected="true"');
  });

  it("非法 tab 回落到「连接」，不渲染空面板",()=>{
    expect(renderAt("/settings?tab=nope")).toContain('id="tab-connection" aria-selected="true"');
  });
});
