#!/usr/bin/env bash
# 家庭图书馆 round-1 一次性环境安装脚本
# 用法: bash docs/1-Flutter迁移与NLC接入/setup_env.sh
# 幂等: 重复运行不会重复装/重复下载
# 平台: Ubuntu / Debian + zsh

set -e

echo "==> [1/6] 安装 Flutter SDK (via snap)"
if ! command -v flutter >/dev/null 2>&1; then
  sudo snap install flutter --classic
else
  echo "    flutter 已安装，跳过"
fi

echo "==> [2/6] 安装 JDK 17 与构建依赖"
sudo apt update -qq
sudo apt install -y openjdk-17-jdk unzip wget

echo "==> [3/6] 下载 Android 命令行工具"
mkdir -p "$HOME/Android/Sdk/cmdline-tools"
cd "$HOME/Android/Sdk/cmdline-tools"
if [ ! -d latest ]; then
  wget -q --show-progress https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip
  unzip -q commandlinetools-linux-11076708_latest.zip
  mv cmdline-tools latest
  rm -f commandlinetools-linux-11076708_latest.zip
else
  echo "    cmdline-tools/latest 已存在，跳过"
fi

echo "==> [4/6] 写入 ~/.zshrc 环境变量"
if ! grep -q "ANDROID_HOME" "$HOME/.zshrc" 2>/dev/null; then
  cat >> "$HOME/.zshrc" <<'EOF'

# Flutter / Android
export ANDROID_HOME="$HOME/Android/Sdk"
export PATH="$PATH:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools"
EOF
  echo "    已追加 ANDROID_HOME 到 ~/.zshrc"
else
  echo "    ~/.zshrc 已包含 ANDROID_HOME，跳过"
fi
# 在当前 shell 也设上，让后续 sdkmanager 立即可用
export ANDROID_HOME="$HOME/Android/Sdk"
export PATH="$PATH:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools"

echo "==> [5/6] 安装 Android 平台与构建工具 (license 自动 accept)"
yes | sdkmanager --licenses >/dev/null 2>&1 || true
sdkmanager "platform-tools" "platforms;android-34" "build-tools;34.0.0"

echo "==> [6/6] 接受 Flutter Android licenses 并执行 flutter doctor"
yes | flutter doctor --android-licenses >/dev/null 2>&1 || true
flutter doctor

echo ""
echo "✅ 安装流程结束。"
echo "   - 如果 flutter doctor 仍有红叉/感叹号，按提示处理（一般是 VS Code 扩展或真机）"
echo "   - 下一步：在 VS Code 装 Flutter 扩展，连接安卓手机开 USB 调试"
echo "   - 验真机连上：flutter devices"
