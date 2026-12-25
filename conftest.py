"""pytest 配置：全部功能都在 GitHub 上，测试只针对脚本与构建产物（不再依赖 FastAPI）。"""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
