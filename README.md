# 三国全书 V2

以 AI Reader V2 的《三国演义》120 回分析数据为底，采用 **AI 底层 + 人工层 + 合并结果** 三层架构，预留《三国志》等多书对照结构。

## 目录说明
- `books.yaml`：书籍清单（当前已导入 `yanyi`《三国演义》，`sanguozhi`《三国志》占位）。
- `fields.yaml`：唯一字段字典，编辑器和网站共用。新增字段只需在这里加一段。
- `registry/entities.yaml`：跨书永久编号登记表（P0001–P1209）。
- `base/yanyi/person/`：《三国演义》AI 底层（程序生成，请勿手改）。
- `edits/person/`：人工层（一人一个 YAML，保存显示名、别名增删、人物合并、头像、表字、籍贯、人物小传）。
- `media/avatars/`：人物头像（`<编号>.webp`）。
- `merged/person/`：合并后的最终数据。
- `site/`：生成的纯静态网站，可直接本地预览，也可直接推送 GitHub Pages。
- `review/`：首次常识清理的复核清单（`cleanup_review.md`、`cleanup_review.csv`、`cleanup_review.xlsx`）。

## 启动本地编辑台
- **Linux / macOS**：运行 `./start_editor.sh`，打开 `http://127.0.0.1:8785/`（静态站预览在 `http://127.0.0.1:8785/site/`）。
- **Windows**：双击 `启动编辑台.bat`。
  - Windows 需安装 Python 3.10+，并执行一次 `pip install pyyaml pillow`（`pyyaml` 必需；`pillow` 可选，用于把上传头像自动裁切压缩为 `.webp`，不装也可直接保存原格式图片）。

## 常用命令
- 手动重建网站：`python3 tools/build.py`
- 从新的 AI Reader 数据库副本重新提取《三国演义》AI 底层（不动人工层）：`python3 tools/extract_yanyi.py --db <data.db路径>`
