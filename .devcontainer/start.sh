#!/usr/bin/env bash
# 在 Codespace 启动时确保 uvicorn 在 8000 端口运行
set -e

APP_DIR="${WORKSPACE_DIR:-$(pwd)}"
cd "$APP_DIR"

if pgrep -f "uvicorn app.main:app" > /dev/null 2>&1; then
  echo "uvicorn 已在运行"
  exit 0
fi

nohup python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 \
  > /tmp/uvicorn.log 2>&1 &
echo "uvicorn 已启动，日志：/tmp/uvicorn.log"