# AirDeck — 手机远程遥控 Mac 与 Antigravity AI（内置 Tailscale）

**AirDeck** 基于开源 `freefall`（MIT）二次开发，整合了三项核心能力：

1. **合规接入 Google AI Ultra / Antigravity 订阅（免 API Key，支持指定模型）**
   - 采用 Thin ACP Client + `freefall mcp` 架构，直接调用本机官方 `agy acp`（不读取/复制任何 OAuth Token，不向 `agy acp` 注入外层 System Prompt）。
   - 支持指定模型：`antigravity:gemini-4-hydrogen-medium`、`antigravity:gemini-helium-medium`、`antigravity:gemini-4-neon-medium`、`antigravity:gemini-4-carbon-medium` 或 `antigravity:default`。
2. **内置 Tailscale (`tsnet`) 节点 + 自动 MagicDNS HTTPS**
   - `tsnet-bridge/` 编译为单二进制 `airdeck-tsnet`，内置 WireGuard 节点，无需在 Mac 上单独安装 Tailscale 桌面端。
   - 自动申请 Tailscale MagicDNS HTTPS 证书（`https://airdeck-mac.<你的tailnet>.ts.net`），让 iPhone Safari / Android Chrome 在 5G 外网也能正常使用麦克风听写和全屏 PWA。
3. **手机端远控 PWA（借鉴 Sharkode 交互设计，MIT 原创实现）**
   - 实时 Mac 画面流 + 点屏点击 + 放大查看
   - 「按住说话 → 可编辑草稿 → 确认发送」语音指令框
   - 虚拟触摸板（单指移动/点击、双指滚轮）+ 虚拟键盘与 Mac 快捷键（`⌘C/⌘V/⌘Z/⌘T/⌘W/Esc` 等）
   - 顶部模型切换、工作模式切换（Background / Dry-run / Drive / Guide）与红色紧急停止按钮

---

## Mac 上一键编译与运行（Apple Silicon, macOS 14+）

### 1. 前置准备
```bash
# 确认官方 Antigravity CLI 已安装并登录你的 Google AI Ultra 账号
agy login --status

# 需要 Apple Command Line Tools、Python 3.11+ (或 uv) 和 Go 1.24+
xcode-select --install   # 如已安装可跳过
```

### 2. 编译打包 `AirDeck.app`（含定制图标与内置 `airdeck-tsnet`）
```bash
bash scripts/build_airdeck_mac.sh
```
生成产物位于 `app/build/AirDeck.app`。首次打开后在 **系统设置 > 隐私与安全性** 授予 AirDeck **录屏与系统录音**、**辅助功能** 和 **麦克风** 权限，并在模型设置中选择 **Antigravity**。

### 3. 一键启动 AirDeck + 内置 Tailscale 手机远控
```bash
bash scripts/airdeck-up.sh
```
会自动：
1. 打开 `AirDeck.app`；
2. 启动内置 Tailscale `tsnet` 节点（默认节点名 `airdeck-mac`）与本地 PWA 服务；
3. 自动打开 Mac 本机配对控制台 `http://127.0.0.1:8767/setup`：
   - **首次运行**：点击页面中的 **打开 Tailscale 授权登录** 登录一次你的 Tailscale 账号（状态保存在 `~/.airdeck/tsnet`，之后免登录）；
   - **登录完成后**：页面自动切换为绿色 **Tailscale HTTPS 已就绪** 并生成 `https://airdeck-mac.<tailnet>.ts.net/pair?token=...` 配对链接；
   - **手机端**：手机打开 Tailscale 客户端 → 在 Safari / Chrome 打开配对链接 → 点「分享 → 添加到主屏幕」，即可得到带 AirDeck 图标的全屏独立 App！

> **提示**：如果想启用自动 HTTPS 证书，请确认 Tailscale 后台（[admin.tailscale.com/admin/dns](https://login.tailscale.com/admin/dns)）已开启 **MagicDNS** 与 **HTTPS Certificates**；若暂未开启，AirDeck 会自动回退到 Tailscale HTTP `:80`。

---

## 原生手机 App 构建与安装（iOS + Android）

手机端推荐安装官方 **Tailscale App**（与 Mac 端内置的 `airdeck-tsnet` 节点登录同一 Tailscale 账号），iPhone 无需付费 \$99 苹果开发者账号即可真机签名安装。

### 1. 原生 iOS App（SwiftUI，`mobile/ios/`）
在 Mac 上安装 Xcode 与 XcodeGen（`brew install xcodegen`）：
```bash
cd mobile/ios
xcodegen generate
open AirDeck.xcodeproj
```
1. 在 Xcode 中选择 `AirDeck` Target → **Signing & Capabilities** → 勾选 *Automatically manage signing* 并选择你的个人免费 Apple ID（Team），若 Bundle ID 冲突把 `dev.airdeck.ios` 改为你自己的唯一前缀即可。
2. 用数据线连上 iPhone，点击 **Run (⌘R)** 安装。
3. 打开手机上的 **AirDeck** → 点 **扫描 Mac 配对二维码**，对准 Mac `http://127.0.0.1:8767/setup` 页面扫码即连。

### 2. 原生 Android App（Kotlin / Jetpack Compose，`mobile/android/`）
用 **Android Studio** 直接打开 `mobile/android/` 目录点击运行，或在已配置 `ANDROID_HOME`（Android SDK 35 + JDK 17）的终端中编译 APK：
```bash
cd mobile/android
gradle assembleDebug
# 输出 APK：app/build/outputs/apk/debug/app-debug.apk
```
安装 APK 后打开 **AirDeck** → 点 **扫描 Mac 配对二维码** 即可配对使用。

