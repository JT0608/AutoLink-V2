# 从一句话到一条可确认的路线

[返回首页](../README.md) · [评测口径](evaluation.md)

## 1. 系统边界

~~~mermaid
flowchart LR
    UI[React 驾驶舱] -->|消息与版本| API[FastAPI]
    API -->|SSE| UI
    API --> S[Sessions]
    S --> G[LangGraph]
    G <-->|检查点| DB[(SQLite)]
    S -->|确认行程| DB
    G --> I[结构化修改与校验]
    I --> M{数据来源}
    M --> L[DeepSeek]
    M --> R[脚本或历史回执]
    G --> A[AMap 适配器]
    A --> H[高德 Web 服务]
    A --> T[MockTransport]
    G --> P[确定性时间计算与排序]
~~~

默认 replay 只走本地分支。在线模式以模型识别行程修改，程序决定后续地点、搜索和路线工具调用。图中每个外部服务均有独立的输入边界。[服务入口](../autolink/api.py)

## 2. LangGraph 工作流

~~~mermaid
flowchart TD
    Start([新一轮]) --> I[interpret 解析并合并状态]
    I -->|取消 / 缺参数 / 失败| Done([本轮结束])
    I -->|可规划| L[locate 定位与直达时间]
    L -->|需充电| S[search 搜索候选]
    L -->|无需充电| C[calculate 计算路线]
    L -->|歧义或不可用| Done
    S -->|首次无站，切换至终点| S
    S -->|有候选| C
    S -->|二次无站或失败| Done
    C --> Done
~~~

[四个图节点](../autolink/sessions.py)产生最多七类可见步骤。interpret 分解为解析、核对、上下文，calculate 分解为测算和最终决策。澄清可以提前结束，搜索可以重复。七个显示步骤不代表七次模型请求。

## 3. 在线单轮调用

~~~mermaid
sequenceDiagram
    participant U as UI
    participant F as FastAPI
    participant G as Sessions
    participant M as DeepSeek
    participant A as 地图适配器
    U->>F: POST /sessions/stream
    F->>G: 校验版本并取得会话锁
    G-->>U: start
    G->>M: 上一轮摘要与本轮文字
    M-->>G: revise(Edit)
    G->>G: schema 校验、规则核对、合并
    G-->>U: progress 解析与合并
    G->>A: 地点和直达耗时
    opt 需要充电
        G->>A: 候选站点
    end
    G-->>U: progress 定位与搜索
    loop 合法候选组合，并发上限 3
        G->>A: 路线耗时
    end
    G->>G: 约束判定与排序
    G-->>U: progress 和 result
~~~

模型只提交 [Edit](../autolink/revision.py)，不能指定站点 ID 或编造行车时间。UI 通过单独的 map 请求获取轨迹。SSE 请求创建失败看 HTTP 状态，流开始后还要检查 error 或 result 帧。

## 4. 会话与版本

~~~mermaid
stateDiagram-v2
    [*] --> Pending: 新建或提交匹配版本
    Pending --> Complete: 本轮决策写入
    Pending --> Pending: 中断后 resume
    Complete --> Pending: 更新需求
    Complete --> Complete: 旧版本写入被拒绝 409
    Complete --> Snapshot: 读取历史版本
    Snapshot --> Complete: 恢复最新会话
    Complete --> Saved: 确认当前可行推荐
    Saved --> Pending: 继续修改
    Saved --> [*]: 删除会话和关联保存
~~~

回放和在线使用不同 thread 前缀。会话锁仅在单进程内生效，版本号防止过期确认。历史视图只读，恢复最新版本不会用旧值回滚数据库。确认按 thread 和 revision 去重。

## 5. 规则与排序

~~~mermaid
flowchart TD
    Edit[模型参数] --> V{格式与语义可核对}
    V -->|否| Stop[澄清或报告服务不可用]
    V -->|是| N[移除无依据的清除参数]
    N --> O{顺序类型}
    O -->|强制| H[固定次序]
    O -->|偏好或自由| B[枚举允许的次序]
    H --> E[计算行车与停留]
    B --> E
    E --> Q{已验证的可行候选}
    Q -->|有| Rank[按可行性、偏好、行车时长排序]
    Q -->|无| All{信息完整}
    All -->|是| No[无可行方案]
    All -->|否| Partial[部分失败或不可用]
~~~

[时间判断](../autolink/itinerary.py)以秒为单位。到达时间等于出发时间加行车和停留。额外行车只计算相对直达多出的驾驶时间。每个站保留最佳顺序，故四条组合可能只展示两个站点。指定候选失效或超限时需要重新选择。

## 6. 回执复用与评测

~~~mermaid
flowchart LR
    Cases[题目和固定上下文] --> D[直接生成回执]
    Cases --> FC[结构化回执]
    FC --> A[线性策略 A]
    FC --> B[条件搜索 B]
    FC --> C[完整策略 C]
    World[固定地图与故障] --> A
    World --> B
    World --> C
    D --> Grade[逐题评分]
    A --> Grade
    B --> Grade
    C --> Grade
    Grade --> CSV[脱敏评分表]
    CSV --> Verify[离线汇总核对]
~~~

直接生成组另见首批可观测地图数据。完整模型回执保留在本地，公开包只包含两个结构化示例和评分投影。历史复算校验请求摘要，避免把修改后的提示词与旧模型结果混用。
