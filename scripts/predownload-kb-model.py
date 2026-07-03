#!/usr/bin/env python3
"""预下载 KB 中文 embedding 模型，供离线打包预置（#33）。

知识库默认 embedding 是 fastembed BAAI/bge-small-zh-v1.5（纯 ONNX，约 90MB），首次
建库时联网下载。离线/镜像分发场景下首次建库会失败——构建时用本脚本把模型预下载到一个
目录，将该目录纳入安装包（electron-builder extraResources），运行时设环境变量
OKAGENT_KB_MODEL_DIR 指向它，fastembed 即从本地加载、无需联网。

用法：
    python scripts/predownload-kb-model.py [目标目录]
    # 缺省目标 ~/.okagent-kb-models

打包流程（待离线打包阶段接入）：
    1. 构建机执行本脚本下载到 <build>/kb-models
    2. electron-builder 把 <build>/kb-models 作为 extraResources 打进包
    3. 启动时 main.cjs 设 OKAGENT_KB_MODEL_DIR=<resources>/kb-models
"""
import sys
from pathlib import Path

MODEL = "BAAI/bge-small-zh-v1.5"


def main() -> int:
    target = (
        Path(sys.argv[1]).expanduser().resolve()
        if len(sys.argv) > 1
        else Path.home() / ".okagent-kb-models"
    )
    target.mkdir(parents=True, exist_ok=True)
    try:
        from fastembed import TextEmbedding
    except ImportError:
        print("缺少 fastembed，请先安装 okagent-kb extra（pip install 'hermes-agent[okagent-kb]'）",
              file=sys.stderr)
        return 2
    print(f"下载 {MODEL} 到 {target} …")
    model = TextEmbedding(MODEL, cache_dir=str(target))
    vec = list(model.embed(["离线打包预置验证"]))[0]
    size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
    print(f"完成：dim={len(vec)}，目录大小 ≈ {size / 1024 / 1024:.1f} MB")
    print(f"运行时设 OKAGENT_KB_MODEL_DIR={target} 即可离线建库。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
