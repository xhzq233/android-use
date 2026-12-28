# android-use UI 参考

本文件只描述 android-use 保留的 UI 语义和视觉能力。App、按键、基础输入和文件
操作见 [ADB 基础操作](adb.md)。

## Dump

```bash
android-use dump
android-use dump --filter "消除"
android-use dump --stats
android-use dump --raw-out /tmp/page.xml
android-use dump --keep-id-regex '.*:id/(badge|dot)$'
```

- `dump` 复用设备侧系统 UiAutomation 会话，输出清洗后的原子树（同时展示文案、`#resource-id`、bounds `(x,y,w,h)` 与中心坐标 `@cx,cy`）；首用自动推送仓库
  内置的小型测试 JAR，不安装 APK、不要求手动管理进程，异常时回退系统
  `uiautomator dump --compressed`。
- 不要同时运行原始 `uiautomator dump`、instrumentation 或其它 UiAutomation 工具；
  android-use 只在确认自身会话已退出后才会启动 stock 回退。
- 支持 `--filter <关键字>`（或 `-q`）按文案、content-desc 或 resource-id 子串过滤树。bounds 为设备像素 `(x,y,w,h)`，末尾 `@cx,cy` 为中心点击坐标。raw XML 有目标但 clean tree 没有时，可用
  `--filter` 或 `--keep-id-regex`；raw XML 也没有时直接查看截图。
- 目标真机首次启动通常约 1 至 3 秒，热 dump 通常约 0.1 至 0.3 秒；回退 stock 时通常
  为 2 至 4 秒。
- Lynx、自绘画布、颜色、透明度和图片效果通常不在树中，必须看截图。

## Tap 和坐标

```bash
android-use tap --text "导入照片" --dump
android-use tap 636 2100 -D --verify-delay 1s
android-use tap --id "iv_close" --dump --filter "相册"
android-use tap --desc "返回" --dump
android-use tap --text "目标项目" --scroll-if-needed --container horizontal --dump
android-use tap --text "导入照片" --verify-change --dump
android-use tap --normalized 0.5 0.75 --mark /tmp/tap-point.png
android-use tap --from-screenshot /tmp/current.png 540 1200
```

- **默认推荐动作内联 `--dump`（短参 `-D`）**：点击后需要查看新页面树时直接加 `--dump` / `-D`（默认等待 `--verify-delay 0.5s` 后复用同一持久 UiAutomation 会话输出清洗树，支持 `500ms`/`1s` 及浮点秒；配 `--filter <关键字>` / `-q` 可直接过滤输出并隐含 `--dump`；`--format json` 同样返回 `tree` 字段），避免点完再单独 `sleep` + `android-use dump`。
- **何时省略 `--dump`**：连续已知多步操作的中间步骤、纯画布/视觉动作后直接 `screenshot`，或随后用 `wait` 等加载边界时。
- `--normalized` 使用 `[0,1]`；`--from-screenshot` 使用原始图片像素。工具返回最终输入坐标。
- 截图与当前设备宽高比或方向不一致时拒绝映射。
- `--text` 匹配 text、content-desc、resource-id 和 class；`--id` 精确或子串（配合 `--contains`）匹配 `resource-id` / 短 id；`--desc` 匹配 `content-desc`；重名用 `--match-index`。
- `--verify-change` 只在明确预期 Activity 或树变化时使用。

## Gesture（多指手势与精准单指拖拽）

```bash
android-use gesture pinch --scale 2.0 --duration 400ms
android-use gesture pinch --center 540,1200 --scale 0.4 --spread 500 --angle 45
android-use gesture pan --from 300,1200 --to 780,1200 --duration 350ms
android-use gesture rotate --angle 45 --radius 180 --duration 400ms
android-use gesture drag --from 540,1600 --to 540,800 --start-hold 500ms --hold 100ms
android-use gesture pinch --normalized --center 0.5,0.5 --scale 1.8 --format json
android-use gesture drag --from-screenshot /tmp/current.png --from 540,1500 --to 540,900
```

- 通过内置持久 `UiAutomation` 会话（协议 v3）直接调用 `UiAutomation.injectInputEvent` 注入逻辑屏幕坐标下的 1–2 指 `MotionEvent`，不安装 APK，自动适配横竖屏逻辑尺寸。
- 复用同一独占 `UiAutomation` 会话，不要与其他 `uiautomator` / instrumentation 工具并发执行；若设备侧安全策略拒绝注入（如未开启安全调试权限），会直接返回错误且不自动重放手势。
- 坐标支持逻辑像素、`--normalized`（`[0,1]`）和 `--from-screenshot IMAGE`；`pinch` / `rotate` 支持 `--center`、`--text`/`--id`/`--desc`（按节点中心定位）或默认屏幕中心；`drag` 也支持用 `--text`/`--id`/`--desc` 指定起点。
- `--spread` 与 `--radius` 单位为逻辑像素；`pinch` 强制起止间距 `>= 60px`；`rotate` 按圆弧分步插值并校验完整扫过圆弧不越界。
- `--hold` 在抬手前静默驻留以抑制惯性（`pinch`/`pan`/`rotate` 默认 `50ms`，`drag` 默认 `100ms`，传 `0ms` 允许惯性）；`--start-hold` 用于按住再拖（如 `500ms` 长按拖拽）。
- 手势结束后如有缩放/回弹动画，截屏验证前留 `300–500ms` 稳定窗口；需要校验 UI 树变化或立即查看树时直接加 `--verify-change` / `--dump`（短参 `-D`，可配 `--filter`/`-q` 与 `--verify-delay`）。

## Wait

```bash
android-use wait --text "重新生成" --timeout 60s
android-use wait --text-gone "正在加载" --after-seen
android-use wait --activity 'EditActivity' --timeout 20s
android-use wait --log 'request_complete' --timeout 20s
android-use wait --screen-stable 500ms --timeout 10s
```

- 文本等待每轮需要一次 dump；Activity 和持续日志仍是更轻量的信号。
- `--log` 只观察 wait 开始后追加到当前健康 logcat 文件的内容。
- `--screen-stable` 适合树不变的异步画面；自绘文字直接查看截图。
- 超时返回最后状态并自动收集证据；把超时当控制流时加 `--no-evidence`。

## Scroll

```bash
android-use scroll-to --text "目标项目" --container horizontal --dump
android-use tap --text "目标项目" --scroll-if-needed --container horizontal --dump
```

`horizontal/vertical` 由可见滚动容器的宽高启发式判断，不是 App 语义。页面存在多个
同向列表时，用 clean tree 中的稳定容器 label 或 `--container-index` 固定目标；`scroll-to` 支持 `--dump`/`-D`（可配 `--filter`/`-q`）直接输出定位后的当前树，需要视觉核对时截图验证。

## Screenshot

```bash
android-use screenshot                   # 默认保存原分辨率 JPEG Q85 (screenshot.jpg)
android-use screenshot /tmp/current.jpg  # 显式 .jpg/.jpeg 输出原分辨率 JPEG Q85
android-use screenshot /tmp/current.png  # 显式 .png 或 --png 输出无损 PNG
```

默认保存原分辨率 JPEG（`--quality 85`，宿主机无 JPEG 编码器时自动回退无损 PNG），显式 `.png` 路径或 `--png` 保持无损 PNG；`--from-screenshot` 同时兼容 JPEG 与 PNG。JSON 输出提供路径、尺寸、格式、字节数和截图耗时。

## Capture

```bash
android-use capture --fps 7 --duration 3s
android-use capture \
  --trigger 'text-gone:正在加载' \
  --before 500ms --after 3s
```

`capture` 输出时间戳 PNG 帧、manifest、contact sheet、中间/结束帧和同期日志。
manifest 的 `actualFps` 是启动采样频率，`deliveryFps` 是帧完成吞吐；验收以有效帧和
实际画面为准。contact sheet 不可用时仍保留 PNG 帧和 manifest。
contact sheet 是可选的 macOS 增强，通过 `xcrun swiftc` 从源码编译，并缓存到
`~/Library/Caches/android-use/`；其他主机仍可录帧并直接查看 PNG。

## 自动失败证据

目标点击/滚动失败、等待超时、动作验证失败和 DeepLink 断言失败会输出
`evidence=<directory>/diagnostics.json`。其中尽可能包含：

- 当前 Activity、分辨率和方向
- 匹配候选与可点击节点 bounds
- clean tree 和 raw XML
- 原生截图
- 当前持续 logcat 路径和健康状态

先读取 diagnostics，再决定是否补命令。参数错误和 raw ADB 错误不会重复采集证据。
