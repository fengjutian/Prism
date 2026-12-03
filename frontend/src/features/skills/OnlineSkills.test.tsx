import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeAll, beforeEach, describe, expect, it, vi} from "vitest";

const mocks=vi.hoisted(()=>({
  searchOnlineSkills:vi.fn(),
  installOnlineSkill:vi.fn(),
}));

vi.mock("../../api",()=>({api:mocks}));
vi.mock("../../preferences/Preferences",()=>({
  usePreferences:()=>({t:(value:string)=>value}),
}));

import {OnlineSkills} from "./OnlineSkills";

let root:Root;
let container:HTMLDivElement;

beforeAll(()=>{
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true;
});

beforeEach(()=>{
  mocks.searchOnlineSkills.mockReset();
  container=document.createElement("div");
  document.body.appendChild(container);
  root=createRoot(container);
});

afterEach(async()=>{
  await act(async()=>root.unmount());
  container.remove();
});

describe("OnlineSkills",()=>{
  it("追加下一页技能而不替换已加载的技能",async()=>{
    mocks.searchOnlineSkills
      .mockResolvedValueOnce({skills:[
        {slug:"first",name:"First",description:null,version:"1.0.0"},
        {slug:"second",name:"Second",description:null,version:"1.0.0"},
      ],total:3})
      .mockResolvedValueOnce({skills:[
        {slug:"third",name:"Third",description:null,version:"1.0.0"},
      ],total:3});

    await act(async()=>{
      root.render(<OnlineSkills canManage packages={[]} onInstalled={async()=>{}} onError={()=>{}}/>);
    });

    expect(container.textContent).toContain("First");
    const loadMore=[...container.querySelectorAll("button")]
      .find((button)=>button.textContent?.includes("加载更多"));
    expect(loadMore).toBeTruthy();

    await act(async()=>loadMore?.click());

    expect(mocks.searchOnlineSkills).toHaveBeenLastCalledWith("",2);
    expect(container.textContent).toContain("First");
    expect(container.textContent).toContain("Third");
    expect(container.textContent).not.toContain("加载更多");
  });
});
