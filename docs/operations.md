# 运行、验证与发布

[首页](../README.md) · [执行流程](architecture.md)

## 本机开发

Python 3.12、Node.js 22、npm。Windows PowerShell 在项目根执行以下命令。安装依赖需要网络。

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
Push-Location web
npm.cmd ci
npm.cmd run build
Pop-Location
$env:AUTOLINK_MODE='replay'
.\.venv\Scripts\python.exe -m uvicorn autolink.api:app --host 127.0.0.1 --port 8000 --no-access-log
~~~

Linux 使用 `python3.12 -m venv .venv` 和 `source .venv/bin/activate`，在 web 下执行 `npm ci && npm run build`，回到根目录后用 `AUTOLINK_MODE=replay python -m uvicorn autolink.api:app --host 127.0.0.1 --port 8000 --no-access-log`。前端构建后重启后端以挂载静态目录。

## 配置和数据

进程变量覆盖根目录 .env，默认 replay。Compose 固定 replay，绑定本机，将 /data 挂到 sessions 卷。切换本地源码服务到 live 前，复制 [.env.example](../.env.example) 到本机 .env，填写 LLM_API_KEY、AMAP_API_KEY，检查模型地址、城市与坐标。清除环境中的 replay 覆盖后再显式选择 live。在线会发送业务数据并可能产生费用。不要把凭据放入前端、构建上下文、截图或仓库。

- `AUTOLINK_DB` 控制 SQLite 路径。`AUTOLINK_NETWORK` 选择 system 或 direct。`AUTOLINK_POI_TTL` 控制地点缓存时间。
- GET /health 检查运行模式，GET /ready 检查配置与数据库读取，均不主动探测上游。接口文档位于 /docs。
- POST /sessions/stream 返回 start、progress、result，发生异常可能收到 error。POST /sessions/messages 提供整轮结果。续轮同时发送 session_id 和 revision。HTTP 409 时恢复最新会话。X-Request-ID 用于关联日志。
- GET /sessions/{sid}/history 按版本读取，POST /sessions/{sid}/resume 恢复最新，POST /sessions/{sid}/confirm 保存当前可行选择。DELETE /sessions/{sid} 会删除关联记录。
- 本地 SQLite 包含原始消息和地点。执行轨迹的地点脱敏不能替代数据库访问控制。保持单用户单进程，勿将服务对公网开放。切换版本前请备份数据卷。

## 验证命令

以下 Python 命令使用已激活的虚拟环境。无需密钥。

~~~sh
python -m pytest -q -W error
python tools/metrics.py
python tools/release.py
~~~

在 web 下运行 `npm run test:scenes`，需要空闲的 18765 端口。Windows 使用根目录 .venv 和本机 Edge，Linux 使用 PATH 中的 python，先用 `npx --no-install playwright-core install --with-deps --only-shell chromium` 安装浏览器。测试启动本地 Uvicorn，临时 SQLite 存在 .local，检查六个场景和静态资源。设置 CAPTURE=1 会生成八张截图。

跨容器核验使用 `docker compose -p autolink-phase54 build` 后运行 `python tools/volume_check.py`。脚本使用两个禁止联网的容器和一个新匿名卷，结束后清理本次容器和卷，不需要已有行程。它验证跨容器复用同一数据卷，不验证卷被删除后的灾难恢复。

## 发布核对

以 V2 为 Git 仓库根目录。[工作流](../.github/workflows/check.yml)包含静态检查、评分核对、浏览器、Python 与容器测试。远端运行结果以 Actions 页面为准。`python tools/release.py --pack` 从显式清单生成 .local/AutoLink-V2-0.5.4-voice.zip，`--check-zip` 对照文件内容和 SHA-256。检查仅覆盖清单文件及已知敏感模式，新增文件需手动更新清单，并在发布前检查暂存区、图片和历史提交。历史 reports、个人求职材料、运行数据库和完整回执不随包分发。发布前由项目所有者确定许可证。
