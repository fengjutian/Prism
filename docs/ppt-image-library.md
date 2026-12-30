# PPT 企业素材与授权图库

管理员在服务端设置环境变量 `PRISM_PPT_LIBRARY`，值为本地 UTF-8 JSON 清单的绝对路径。将清单放在普通用户和智能体不可写的目录。服务每次检索读取清单，修改条目后无需重启。首次更改环境变量后重启后端。

先将企业图片或已获许可的图库文件导入 Prism 产物库，按企业规则授权给使用者。用真实租户 ID 和图片产物 ID 替换示例值。来源 enterprise 表示企业素材，licensed 表示已授权图库。license 填内部授权记录号，禁止填访问密钥。管理员审核素材的用途、署名要求与许可范围后再设置 approved。只放入可直接用于目标演示文稿的图片。

```json
{
  "tenant-example": [
    {
      "artifact_id": "asset_example",
      "source": "licensed",
      "title": "团队例会",
      "tags": ["会议", "办公", "协作", "meeting"],
      "license": "LICENSE-EXAMPLE",
      "approved": true,
      "expires": "2028-12-31"
    }
  ]
}
```

清单上限 2 MB，每租户最多读取前 500 条。到期日按 UTC 含当天计算。检索先校验当前用户的产物读取权限，绑定后再走标准文档权限检查。清单只影响自动检索选图，过期后如需撤销原文件访问，请同步更新产物权限。系统不访问外部图库，也不自动判断法律授权或添加署名。

## 工具使用

- `ppt.design_memory` 传 `{"image_query":"会议纪要"}`，返回最多 12 条匹配。检索用中英文概念词、中文相邻双字及标签加权，match_weight 仅用于排序。
- `ppt.create_deck` 传 `use_library=true`。先使用指定图片，再为封面、场景和带 image_brief 的合适页面选图。每页最多检查 6 个候选，每份最多选 8 张。保留布局或 imagery=native 时跳过。没有可用图片时沿用原排版流程。library_selections 的 input_page 对应拆页前的页码。
- `picture_audit` 按输出页记录图片问题。扫描宽高均不小于 1 英寸的顶层图片。空白、变形阻止正式交付。相似、低细节和清晰度提示需要复核。cover 按颜色和边缘分布裁剪，需完整保留主体时选 contain。人脸、商标、水印、文字和授权信息仍需人工复核。
- `media.generate_image` 传 `ppt_quality=check` 时校验图片，不合格不入库。服务端设置 `PRISM_PPT_IMAGE_RETRY=1` 且调用传入 `ppt_quality=retry_once` 时，质量不合格后最多再请求一次，可能产生两次费用。默认关闭。仅在用户同意费用且允许发送提示词时启用。图库检索和 PPT 审核不会主动发送图片给生图服务。
