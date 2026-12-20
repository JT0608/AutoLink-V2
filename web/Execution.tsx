type Values = Record<string, string | number | boolean | null>;
export type Execution = {
  request_id: string;
  source: string;
  historical_ms?: number;
  usage?: {
    input: number | null;
    output: number | null;
    cached: number | null;
  };
  steps: { name: string; ms: number; result: Values }[];
  changes: { field: string; reason: string }[];
  raw?: Values;
  normalized?: Values;
  intent: Values;
};
export const labels: Record<string, string> = {
  parse: "意图解析",
  normalize: "参数核对",
  context: "更新上下文",
  locate: "地点与直达耗时",
  search: "搜索充电站",
  calculate: "路线测算与约束检查",
  decision: "最终决策",
  status: "状态",
  changes: "修正项",
  direct_seconds: "直达秒数",
  area: "搜索轮次",
  stations: "站点数",
  checked: "核算路线",
  failed: "失败",
  feasible: "可行候选",
  calls: "地图调用",
  action: "操作",
  slack_seconds: "剩余秒数",
  extra_seconds: "绕行秒数",
  recommended: "推荐行程",
  no_feasible: "无可行方案",
  planning: "规划中",
  clarify: "需要补充",
  unavailable: "暂不可用",
  cancelled: "已取消",
  partial: "查询不完整",
  direct: "直达",
  no_candidates: "无候选",
};
function describe(data: Values) {
  return (
    Object.entries(data)
      .filter(([, v]) => v != null)
      .map(
        ([k, v]) => (labels[k] ?? k) + " " + (labels[String(v)] ?? String(v)),
      )
      .join(" · ") || "无"
  );
}
export function ExecutionView({ run }: { run: Execution }) {
  const u = run.usage;
  const source =
    run.source === "live"
      ? "在线模型"
      : run.source === "script"
        ? "本地脚本"
        : "历史回执 · " + run.source + " · 原耗时 " + run.historical_ms + " ms";
  return (
    <section className="execution">
      <strong>{source}</strong>
      <p>
        {u
          ? "Token 输入 " +
            (u.input ?? "未知") +
            " · 输出 " +
            (u.output ?? "未知") +
            " · 缓存命中 " +
            (u.cached ?? "未知")
          : run.source === "script"
            ? "未调用模型"
            : "无用量记录"}
      </p>
      <ol>
        {run.steps.map((s, i) => (
          <li key={i}>
            <div>
              <b>{labels[s.name] ?? s.name}</b>
              <small>{s.ms} ms</small>
            </div>
            <p>{describe(s.result)}</p>
            {s.name === "normalize" &&
              run.changes.map((c) => (
                <p className="correction" key={c.field}>
                  <code>
                    {c.field}　{String(run.raw?.[c.field] ?? "未设置")} →{" "}
                    {String(run.normalized?.[c.field] ?? "移除")}
                  </code>
                  <br />
                  {c.reason}
                </p>
              ))}
          </li>
        ))}
      </ol>
      <details>
        <summary>查看参数与会话状态</summary>
        {(
          [
            ["解析结果", run.raw],
            ["核对结果", run.normalized],
            ["当前状态", run.intent],
          ] as const
        ).map(([name, v]) => (
          <p key={name}>
            {name}
            <br />
            <code>{v ? describe(v) : "未生成"}</code>
          </p>
        ))}
      </details>
      <p>
        请求 ID　<code>{run.request_id}</code>
      </p>
    </section>
  );
}
