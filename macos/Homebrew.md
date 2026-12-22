# Homebrew 安装 FlockTrack

适用于 Apple Silicon、macOS 15 及以上。安装后运行 `flocktrack` 打开浏览器工作区，或运行 `flocktrack "$HOME/Pictures"`。不需要安装 DMG。首次运行由 uv 准备 Python 3.12 和锁定版本的依赖，需要联网，后续复用用户缓存。

## 本机测试

在项目根目录运行以下命令。生成脚本打包当前 Git 提交，测试期间保留生成目录。

```bash
python3 macos/homebrew.py 0.1.0-beta --local
tap="$PWD/build/brew-local/homebrew-tap"
git -C "$tap" init
git -C "$tap" add Formula/flocktrack.rb
git -C "$tap" commit -m "Local FlockTrack formula"
brew tap flocktrack/local "$tap"
brew install flocktrack/local/flocktrack
"$(brew --prefix)/bin/flocktrack" --help
```

已有开发版或 DMG 命令时，用 `type -a flocktrack` 检查优先级。测试完成后，可用 `HOMEBREW_NO_AUTOREMOVE=1 brew uninstall --formula flocktrack` 和 `brew untap flocktrack/local` 清理。不要同时安装测试版和公开版公式。

## 从 GitHub 发布

以下以 OWNER 为 GitHub 账号或组织名，发布前替换占位符。先确认 HEAD 是目标版本，标签与版本号一致。

```bash
python3 macos/homebrew.py 0.1.0-beta --github OWNER/flocktrack
```

1. 将生成的 `dist/brew/flocktrack-0.1.0-beta.tar.gz` 原样上传至 `OWNER/flocktrack` 的 `v0.1.0-beta` Release。GitHub 自动生成的源码包校验值不同。
2. 将同时生成的 `dist/brew/homebrew-tap/Formula/flocktrack.rb` 提交到 `OWNER/homebrew-tap` 仓库的 `Formula/flocktrack.rb`。每次更新一起替换版本、下载地址和 SHA-256，勿覆盖已发布版本的附件。
3. 发布后用户可用以下命令安装和升级。

```bash
brew install OWNER/tap/flocktrack
flocktrack --help
brew upgrade OWNER/tap/flocktrack
```

## 可选的 Orca 技能

运行 `flocktrack --install-orca`，在 Orca 中新建 Codex 对话。技能目录链接跟随 Homebrew 的当前版本，同名旧技能会保留。需要移除时，先执行 `flocktrack --uninstall-tools`，再执行 `brew uninstall --formula flocktrack`。卸载保留照片、工作进度和 `~/Library/Caches/FlockTrack/brew-*` 运行环境缓存。
