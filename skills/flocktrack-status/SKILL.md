---
name: flocktrack-status
description: 在 Orca 对话中控制已打开的 FlockTrack 窗口，预览、确认或取消导出当前鸟或全部目标的 JPG 截图，按日期或星级筛选鸟类照片、列出匹配文件名、按文件名或序号跳转和前后翻图。汇总跟踪失败原因，定位待复核照片供人工重新标记。查询本机 FlockTrack 鸟群跟踪窗口、当前照片目录、星级和日期筛选、目标鸟、模型、跟踪进度及结果计数，或将 Orca 当前对话关联到指定 FlockTrack 窗口。
---

以下命令优先使用 PATH 中的 `flocktrack`。找不到时检查 `/opt/homebrew/bin/flocktrack` 和 `~/.local/bin/flocktrack`。

运行 `flocktrack --status` 获取当前状态。只回答用户询问的内容。不要为查询而创建新实例或修改照片。

找不到唯一窗口时，用 `flocktrack --list`。live=false 表示只有服务，尚无近期页面状态。若有多个候选，按用户指定的目录或界面左侧窗口编号定位，仍不明确时请用户选择。用 `--status ID` 单次查询。用户明确要求持续关联时使用 `--bind ID`，解除用 `--unbind`。只使用列表返回的 12 位十六进制窗口编号。

- selected 是正在浏览的照片，processing 是正在处理的照片，remaining 包含当前待处理段中还未完成的照片。tracking=false 且 remaining 大于零通常表示可续跑。
- total 和 starred 指当前目录照片和带星数量，filtered 是筛选后数量。rating 的 all、0、1、2 至 5、=N 分别表示全部、未标星、带星、至少对应星级、恰好 N 星。
- counts 是当前目标完整序列各状态数量。review 是校验失败、点阵对不上、待人工确认之和，不能把模糊、不再连续或未处理都算作失败。found 仅统计明确判断目标在场的结果。
- target 是目标编号，species 是已有标注。没有标注时不要猜物种。mode=template 时只用模板，agent/model 是已选配置。
- updated 为 Unix 秒。状态过旧、页面暂停或存在冲突时说明限制，避免把上次状态称作实时进度。

## 控制浏览

用户要求筛选、打开或定位照片时，通过 `flocktrack` 调用下面的选项。在同一条命令里组合筛选与定位。需要明确窗口时加 `--window ID`，不更改对话绑定。文件名作为单个参数传递，按 shell 规则转义，不执行照片名中的命令。

- 「打开昨天拍的照片」用 `--clear --date yesterday`。「今天」用 today，指定日用 YYYY-MM-DD，日期未知用 unknown。
- 「找出所有带星的照片」用 `--clear --stars 1 --matches`。「昨天三星以上」用 `--clear --date yesterday --stars 3 --matches`。只要三星用 `--stars '=3'`。
- 「在这些里面」保留未提及的已有条件，省略 --clear。「取消日期筛选」用 `--date all`，「清除全部筛选」用 `--clear`。
- 「打开第二张」用 `--nth 2`，以当前筛选结果从 1 开始计数。前后翻图用 `--prev`、`--next`。按文件名用 `--photo DSC05178.ARW`，若被筛选隐藏，说明原因；明确请求在全目录定位时加 --clear。
- `--matches` 单独使用只列当前匹配项。每次至多 100 个文件名，按需加 `--offset 100` 继续。纯状态提问保持界面不变，不为获取统计自行切换筛选。
- 依据返回的 filtered、selected 和 matches 报告实际结果，包括零匹配。超时先用 --status 核对，不盲目重复翻页。浏览指令不触发跟踪、打星或导出。

## 失败汇总与人工复核

- 用户问「哪几张跟踪失败了」时运行 `flocktrack --reviews`，按当前目标列出清单序号 number、文件名、拍摄时间、状态和原因。review 为待复核总数，hidden 表示被浏览筛选隐藏。每页 20 条，按需加 `--offset 20` 等继续。模糊、不再连续单独说明。
- 用 `flocktrack --review 2` 打开当前清单第二张。用 `--review next` 或 `--review prev` 循环跳转。若指的是之前给出的清单，请按当时的目标编号核对，优先用 `--review DSC03672.ARW` 定位具体文件，防止修正后编号变化。不要用 --nth 代替复核定位。
- 复核定位会显示原图，必要时解除挡住该照片的筛选，保留当前目标。提示用户重画框、按需要点选目标，再按回车确认新锚点并点击「从修正处继续跟踪」。清单只在确认或跟踪结果更新后改变。不要代替用户确认位置。

## 对话导出 JPG

1. 「导出目标图」「把这只鸟的照片都导出来」默认指当前目标。先用 `flocktrack --window ID --export current` 预览。明确说所有目标时用 `--export all`。若用户只想导出当前单张或筛选子集，不要用批量导出代替。浏览筛选不限制导出范围。
2. 预览可加 `--dest "父目录"`、`--prefix "前缀"`、`--naming species|original|target|sequence`。分别是原名加已知物种、仅原名、目标编号加原名、每目标从 0001 编号。路径和前缀作为独立参数安全引用。默认父目录取自实际预览。path 是包含时间和唯一编号的新批次目录，每个目标有子目录。不得将示例路径当作用户选择。
3. **停在预览，回到对话等用户确认。** 用中文列明目标范围、每目标张数和总数、实际目录、命名规则及一两个 examples。说明尚未写文件，询问是否按此导出或修改。保留返回的 window 和 preview。目录或命名等任一设置更改时，保留其余选项，重新预览并再次等待确认。预览只在同一对话和窗口内有效 15 分钟。
4. 仅在用户确认当前预览后执行 `flocktrack --window ID --confirm-export CODE`，CODE 用最新 preview。用户取消时用 `--cancel-export CODE`。不要自行确认、重试写入或改用界面按钮绕过确认。预览过期或目标、截图有变化时重新预览并征求确认。
5. 成功时返回实际 count、targets 和可点击的本地 path。失败或结果未知时告知具体情况，先核对目录，避免重复导出。无截图时不用继续询问目录。
