import { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import {
  History,
  Bookmark,
  Plus,
  Send,
  Check,
  Activity,
  ChevronUp,
  X,
  Route,
  Clock3,
  Zap,
  RotateCw,
  Package,
  House,
  CircleDot,
  Trash2,
  CarFront,
  Layers,
  MessagesSquare,
  ArrowRight,
  ListChecks,
  ShieldCheck,
  GitBranch,
  CirclePlay,
  TriangleAlert,
} from "lucide-react";
import { Voice } from "./Voice";
import { MapView, type Geometry } from "./Map";
import { labels, ExecutionView, type Execution } from "./Execution";
import "./style.css";

type RouteData = {
  id: string;
  station: string;
  arrival: string;
  extra_seconds: number;
  drive_seconds: number;
  dwell_minutes: number;
  feasible: boolean;
  stops: string[];
  conflicts: string[];
};
type Answer = {
  session_id: string;
  revision: number;
  text: string;
  intent: {
    destination: string;
    pickup?: string;
    priority?: string;
    order?: string;
    charge_minutes: number;
    pickup_minutes: number;
    deadline: string;
    max_extra_minutes: number;
  };
  departure: string;
  message: string;
  status: string;
  traffic: boolean;
  execution?: Execution;
  trace: string[];
  model_calls: number;
  map_calls: number;
  warnings: string[];
  coverage?: { total: number; succeeded: number; failed: number };
  calls?: {
    tool: string;
    attempt: number;
    ms: number;
    error: string | null;
    wait_ms?: number;
    backoff_ms?: number;
  }[];
  best_id: string;
  options: RouteData[];
  direct_route?: RouteData;
};
type Entry = Pick<Answer, "session_id" | "revision" | "text"> & {
  route?: RouteData;
  saved_at?: string;
  pending?: boolean;
};
type Stage = { node: string; elapsed_ms: number; steps?: Execution["steps"] };
const names: Record<string, string> = {
  interpret: "理解意图",
  locate: "查询直达路线",
  search: "搜索充电站",
  calculate: "校验行程约束",
};
const status: Record<string, string> = {
  clarify: "需要补充信息",
  unavailable: "服务暂不可用",
  no_candidates: "未找到站点",
  no_feasible: "暂无可行方案",
  partial: "路线查询不完整",
  recommended: "推荐行程",
  direct: "直达行程",
  cancelled: "行程已取消",
};
const example =
  "我在东直门取件4分钟，还要充电12分钟，最好先充电，最晚18:56回家";
const full = "先取快递，再快充15分钟，回家，最多绕10分钟，19:00前到家";
const strict = "必须先充电12分钟再到东直门取件4分钟，18:56前到家";
const scenes = [
  {
    title: "多任务规划",
    icon: ListChecks,
    info: "取件、快充、回家，对比两个站点的到达时间。",
    text: full,
  },
  {
    title: "多轮修改",
    icon: MessagesSquare,
    info: "取消取件，保留原来的充电时长和截止时间。",
    text: full,
    next: "快递明天拿，充电时间不变",
  },
  {
    title: "强制顺序冲突",
    icon: ShieldCheck,
    info: "必须先充电，18:56 前无法到家。查看超限原因。",
    text: strict,
  },
  {
    title: "偏好纠错",
    icon: GitBranch,
    info: "同一截止时间，改为最好先充电。查看参数如何修正。",
    text: example,
  },
  {
    title: "部分查询失败",
    icon: TriangleAlert,
    info: "模拟一个站点请求失败，点击重新查询恢复。",
    text: full,
    event: "partial",
  },
  {
    title: "历史版本恢复",
    icon: History,
    info: "修改充电时长后回看第一轮，再恢复最新会话。",
    text: full,
    next: "充电改成10分钟",
    history: true,
  },
];
const base = "/sessions/";
const time = (s: string) => s.slice(11, 16);
const minutes = (s: number) => Math.ceil(s / 60);
async function request(
  url: string,
  data?: unknown,
  method = data ? "POST" : "GET",
) {
  const r = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: data ? JSON.stringify(data) : undefined,
  });
  if (!r.ok) {
    const d = (await r.json()).detail;
    throw Error(typeof d === "string" ? d : "请求失败，请检查输入");
  }
  return r;
}
const get = async (url: string, data?: unknown) =>
  (await request(url, data)).json();
function App() {
  const [driving, setDriving] = useState(
    () => sessionStorage.getItem("auto-layout") !== "detail",
  );
  function layout(simple: boolean) {
    setDriving(simple);
    sessionStorage.setItem("auto-layout", simple ? "drive" : "detail");
    setExpanded(false);
    setPreviewId(primary || "");
    setErr("");
  }
  const [mode, setMode] = useState(""),
    [scene, setScene] = useState(""),
    [now, setNow] = useState(new Date()),
    [r, setAnswer] = useState<Answer>(),
    [id, setPreviewId] = useState(""),
    [geo, setGeo] = useState<Record<string, Geometry>>({}),
    [draft, setDraft] = useState(""),
    [busy, setBusy] = useState(true),
    [err, setErr] = useState(""),
    [panel, setPanel] = useState(""),
    [items, setItems] = useState<Entry[]>([]),
    [saved, setSaved] = useState(false),
    [old, setHistorical] = useState(false),
    [stages, setStages] = useState<Stage[]>([]),
    [expanded, setExpanded] = useState(false),
    [turns, setTurns] = useState<Answer[]>([]);
  const dialog = useRef<HTMLDialogElement>(null);
  const demo = mode === "replay",
    opts = r?.direct_route ? [r.direct_route] : r?.options || [],
    route = opts.find((o) => o.id === id) || opts[0];
  const primary = r?.direct_route?.id || r?.best_id;
  const allowed = !!route?.feasible && route.id === primary && !old && !busy;
  function guard(fn: () => Promise<unknown>) {
    setErr("");
    setBusy(true);
    return fn()
      .catch((e) => {
        setExpanded(false);
        setErr(e.message);
        setPanel("");
      })
      .finally(() => setBusy(false));
  }
  function clear() {
    setScene("");
    setExpanded(false);
    localStorage.removeItem("auto-" + mode);
    setAnswer(undefined);
    setGeo({});
    setPreviewId("");
    setSaved(false);
    setHistorical(false);
    setStages([]);
    setErr("");
    setDraft("");
    setTurns([]);
  }
  async function show(a: Answer, m: string, historical = false) {
    setAnswer(a);
    setPreviewId(a.direct_route?.id || a.best_id || "");
    setHistorical(historical);
    setGeo({});
    setSaved(historical);
    localStorage.setItem("auto-" + m, a.session_id);
    const path = base + a.session_id;
    const [history, trips]: [Answer[], Entry[]] = await Promise.all([
      get(path + "/history"),
      get("/trips"),
    ]);
    setTurns(history);
    setSaved(
      trips.some(
        (t) => t.session_id === a.session_id && t.revision === a.revision,
      ),
    );
    setGeo(
      await get(
        path + "/map?revision=" + a.revision + "&historical=" + historical,
      ),
    );
  }
  async function open(sid: string, m = mode, revision?: number) {
    setPanel("");
    setExpanded(false);
    setStages([]);
    setDraft("");
    if (revision) {
      const list: Answer[] = await get(base + sid + "/history");
      const target = list.find((x) => x.revision === revision);
      if (!target) throw Error("找不到对应版本");
      await show(target, m, true);
    } else await show(await get(base + sid + "/resume", {}), m);
  }
  async function plan(
    text: string,
    event = "normal",
    m = mode,
    previous: Answer | null = r ?? null,
  ) {
    setStages([]);
    setDraft("");
    setExpanded(true);
    const body = {
      text,
      event,
      session_id: previous?.session_id,
      revision: previous?.revision,
    };
    performance.clearMeasures("sse-first");
    performance.clearMeasures("sse-end");
    const started = performance.now();
    const response = await request(base + "stream", body);
    const reader = response
      .body!.pipeThrough(new TextDecoderStream())
      .getReader();
    let buffer = "",
      result: Answer | undefined;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += value;
      const frames = buffer.split("\n\n");
      buffer = frames.pop()!;
      for (const f of frames) {
        const [event, line] = f.split("\n"),
          data = JSON.parse(line.slice(6));
        if (event === "event: start") {
          performance.measure("sse-first", { start: started });
          localStorage.setItem("auto-" + m, data.session_id);
        }
        if (event === "event: progress") setStages((prev) => [...prev, data]);
        if (event === "event: result") {
          performance.measure("sse-end", { start: started });
          result = data;
        }
        if (event === "event: error") throw Error(data.message);
      }
    }
    if (!result) throw Error("连接中断，请从历史会话恢复");
    setExpanded(m === "replay" && text === example);
    await show(result, m);
    return result;
  }
  function runScene(s: (typeof scenes)[number]) {
    if (!demo || busy) return;
    layout(false);
    setPanel("");
    clear();
    setScene(s.title);
    guard(async () => {
      const first = await plan(s.text, s.event, mode, null);
      if (s.next) await plan(s.next, "normal", mode, first);
      if (s.history) await open(first.session_id, mode, first.revision);
    });
  }
  useEffect(() => {
    guard(async () => {
      const { mode: m, configured } = await get("/health");
      setMode(m);
      if (!configured) throw Error("请检查服务端模型与地图配置");
      const sid = localStorage.getItem("auto-" + m);
      if (
        sid &&
        (await get("/sessions")).some((x: Entry) => x.session_id === sid)
      )
        await open(sid, m);
      else if (m === "replay") await plan(full, "normal", m);
    });
    const t = setInterval(() => setNow(new Date()), 10000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    if (panel) dialog.current?.showModal();
    else dialog.current?.close();
  }, [panel]);
  function list(trips = false) {
    guard(async () => {
      setItems(await get(trips ? "/trips" : "/sessions"));
      setPanel(trips ? "我的行程" : "历史会话");
    });
  }
  function send(text: string, event = "normal") {
    if (!busy && text.trim()) guard(() => plan(text.trim(), event));
  }
  function confirm() {
    guard(async () => {
      await get(base + r!.session_id + "/confirm", {
        revision: r!.revision,
        option_id: route.id,
      });
      setSaved(true);
      setPanel("");
    });
  }
  const hasPickup = !!r?.intent.pickup;
  const steps = busy
    ? stages.flatMap((s) => s.steps || [])
    : r?.execution?.steps || [];
  const constraint =
    r?.intent.order === "charge_first"
      ? "必须先充电"
      : r?.intent.order === "pickup_first"
        ? "必须先取件"
        : r?.intent.priority === "charge"
          ? "优先充电"
          : r?.intent.priority === "pickup"
            ? "优先取件"
            : r?.intent.order === "auto"
              ? "顺序不限"
              : "";
  const disabled = busy || old;
  const legs = route && r ? ["起点", ...route.stops, r.intent.destination] : [];
  const good =
    !!r && !!route && route.feasible && route.id === primary && !old && !err;
  const eta = route && time(route.arrival);
  const destination = r?.intent.destination || "目的地";
  const spokenTime = eta
    ? Number(eta.slice(0, 2)) +
      "点" +
      (Number(eta.slice(3)) || "整") +
      (eta.endsWith("00") ? "" : "分")
    : "";
  const summary = err
    ? "操作未完成，请重新检查。"
    : !r
      ? "请说出行程需求。"
      : old
        ? "这是历史版本，请先恢复最新会话。"
        : saved
          ? "行程已保存在本机。"
          : good
            ? (demo ? "模拟行程。" : "") +
              (r.coverage?.failed ? "部分路线未查到。" : "") +
              [...route.stops, destination].join("，再到") +
              "，预计" +
              spokenTime +
              "到达，" +
              (route.extra_seconds
                ? "多开" + minutes(route.extra_seconds) + "分钟。"
                : "无需绕行。")
            : r.message +
              (demo && r.status === "clarify"
                ? "回放模式可说直接回家或重新规划。"
                : "");
  const timeline = (
    <div className="timeline">
      {legs.map((name, i) => {
        const last = i === legs.length - 1,
          charge = name === route.station,
          Icon = !i ? CircleDot : last ? House : charge ? Zap : Package;
        return (
          <div key={i}>
            <Icon
              size={18}
              color={
                !i
                  ? "#55cfff"
                  : last
                    ? "#c8d8ef"
                    : charge
                      ? "#54eabe"
                      : "#ffc17a"
              }
            />
            <span title={name}>{name}</span>
            <small>
              {!i
                ? time(r!.departure) + " 出发"
                : last
                  ? time(route.arrival) + " 到达"
                  : ((charge
                      ? r!.intent.charge_minutes
                      : r!.intent.pickup_minutes) || "未设") + " 分钟"}
            </small>
          </div>
        );
      })}
    </div>
  );
  return (
    <div className={driving ? "drive" : "detail"}>
      <header>
        <div className="brand">
          <svg width="40" height="36" viewBox="0 0 40 36">
            <path
              fill="#46deff"
              d="M0 32L17 3H26L9 32Z M14 32L22 18H30L22 32Z"
            />
            <path fill="#95eaff" d="M28 6L40 32H30L24 14Z" />
          </svg>
          AutoLink
        </div>
        <span className="subtitle">智能出行</span>
        <span className="mode">
          <i />
          {demo ? "模拟回放" : mode ? "在线规划" : "连接中"}
        </span>
        <nav>
          <button
            className="layout"
            disabled={busy}
            onClick={() => layout(!driving)}
          >
            {driving ? <ListChecks /> : <CarFront />}
            {driving ? "详情" : "驾驶视图"}
          </button>
          {demo && (
            <button
              className="launch"
              aria-label="场景演示"
              disabled={busy}
              onClick={() => setPanel("场景演示")}
            >
              <CirclePlay />
              场景演示
            </button>
          )}
          {!driving && (
            <>
              <button
                disabled={busy}
                onClick={() => list()}
                aria-label="历史会话"
              >
                <History /> <span>历史会话</span>
              </button>
              <button
                disabled={busy}
                onClick={() => list(true)}
                aria-label="我的行程"
              >
                <Bookmark />
                <span>我的行程</span>
              </button>
            </>
          )}
          <b>
            {now.toLocaleTimeString("zh-CN", {
              hour: "2-digit",
              minute: "2-digit",
              hour12: false,
            })}
          </b>
        </nav>
      </header>
      <main>
        <div className="left">
          <MapView
            key={(r?.session_id || "") + r?.revision}
            geo={geo[route?.id]}
            alternatives={
              driving
                ? []
                : opts
                    .filter((o) => o.id !== route?.id && geo[o.id])
                    .map((o) => ({
                      id: o.id,
                      station: o.station,
                      geometry: geo[o.id],
                      feasible: o.feasible,
                    }))
            }
            select={setPreviewId}
            demo={demo}
            station={route?.station}
            conflict={!!route && !route.feasible}
          />
          {old && !busy && !geo[route?.id] && (
            <div className="notice">该历史版本没有保存轨迹</div>
          )}
          {route && (
            <div className={"arrival" + (route.feasible ? "" : " late")}>
              <span>
                {!route.feasible
                  ? "超出限制"
                  : id && id !== primary
                    ? "候选预览"
                    : "预计到达"}
              </span>
              <b>{time(route.arrival)}</b>
              <span>
                行车 {minutes(route.drive_seconds)} 分 · 停留{" "}
                {route.dwell_minutes} 分
              </span>
            </div>
          )}
          {!driving && (
            <div className={"trace" + (expanded ? " open" : "")}>
              <button
                aria-expanded={expanded}
                onClick={() => setExpanded(!expanded)}
              >
                <Activity color="#4bdfff" />
                <strong>执行轨迹</strong>
                {steps.length > 0 && (
                  <span className="count">{steps.length} 步</span>
                )}
                <small>
                  {busy
                    ? stages.length
                      ? names[stages.at(-1)!.node] + " 已完成"
                      : "正在规划…"
                    : r
                      ? "模型 " +
                        r.model_calls +
                        " 次　" +
                        (demo ? "模拟地图 " : "地图 ") +
                        r.map_calls +
                        " 次"
                      : "等待输入"}
                </small>
                <ChevronUp className={expanded ? "flip" : ""} />
              </button>
              {steps.length > 0 && (
                <ol className="rail" aria-label="执行步骤" aria-live="polite">
                  {steps.map((s, i) => (
                    <li
                      key={i}
                      title={labels[s.name] + " · " + s.ms + " ms"}
                      className={
                        [
                          "no_feasible",
                          "unavailable",
                          "partial",
                          "clarify",
                        ].includes(String(s.result.status))
                          ? "attention"
                          : ""
                      }
                    >
                      <i />
                      {(
                        {
                          parse: "解析",
                          normalize: "核对",
                          context: "记忆",
                          locate: "定位",
                          search: "搜索",
                          calculate: "测算",
                          decision: "决策",
                        } as Record<string, string>
                      )[s.name] || s.name}
                    </li>
                  ))}
                </ol>
              )}
              {expanded && (
                <article>
                  {(busy || !r?.execution) &&
                    stages.map((s, i) => (
                      <div key={i}>
                        {names[s.node]} <small>累计 {s.elapsed_ms} ms</small>
                      </div>
                    ))}
                  {!busy && r && (
                    <>
                      {r.execution ? (
                        <ExecutionView run={r.execution} />
                      ) : (
                        <p>{r.trace.join(" → ")}</p>
                      )}
                      {r.coverage && r.coverage.total > 0 && (
                        <p>
                          经停路线已核算 {r.coverage.succeeded} /{" "}
                          {r.coverage.total} 条
                        </p>
                      )}
                      {r.calls?.map((c, i) => (
                        <div key={i}>
                          {c.tool} · 第 {c.attempt} 次{" "}
                          <small>
                            {c.error || "成功"} · {c.ms} ms{" "}
                            {c.backoff_ms ? "退避 " + c.backoff_ms + " ms" : ""}
                          </small>
                        </div>
                      ))}
                      {r.warnings.map((w) => (
                        <p key={w}>{w}</p>
                      ))}
                    </>
                  )}
                </article>
              )}
            </div>
          )}
        </div>
        {driving ? (
          <aside className="drivePanel">
            <section className={"driveSummary" + (!good && r ? " risk" : "")}>
              <div className="driveLabel">
                <i />
                {busy
                  ? "正在处理"
                  : old
                    ? "历史版本"
                    : err
                      ? "操作未完成"
                      : saved
                        ? "已保存到本机"
                        : good
                          ? "预计到达"
                          : r
                            ? status[r.status]
                            : "准备出发"}
              </div>
              {busy ? (
                <h1>请稍候…</h1>
              ) : good ? (
                <>
                  <h1>
                    {eta}
                    <small>
                      {minutes(route.drive_seconds) + route.dwell_minutes} 分钟
                    </small>
                  </h1>
                  <div className="driveStops">
                    {[...route.stops, destination].map((name, i) => (
                      <span key={i}>
                        {i > 0 && <ArrowRight />}
                        {name}
                      </span>
                    ))}
                  </div>
                  <p>
                    {route.extra_seconds
                      ? "绕行 " + minutes(route.extra_seconds) + " 分钟"
                      : "无需绕行"}
                    {r.intent.deadline &&
                      "　·　" + r.intent.deadline + " 前到达"}
                    {r.coverage?.failed ? "　·　部分路线未核算" : ""}
                  </p>
                </>
              ) : (
                <>
                  <h1 className="short">
                    {err
                      ? "请重试"
                      : old
                        ? "查看最新行程"
                        : r
                          ? status[r.status]
                          : "想去哪儿？"}
                  </h1>
                  <p>
                    {err ||
                      r?.message ||
                      (demo ? "试试说“直接回家”" : "说出目的地和经停需求")}
                  </p>
                </>
              )}
            </section>
            {old ? (
              <button
                className="primary"
                disabled={busy}
                onClick={() => guard(() => open(r!.session_id))}
              >
                恢复最新会话
              </button>
            ) : (
              <>
                {good ? (
                  <button
                    className="primary saveDrive"
                    onClick={confirm}
                    disabled={!allowed || saved}
                  >
                    {saved ? (
                      <>
                        <Check />
                        已保存
                      </>
                    ) : (
                      <>
                        <Bookmark />
                        确认保存
                      </>
                    )}
                  </button>
                ) : (
                  r &&
                  !busy && (
                    <button
                      className="primary"
                      onClick={() =>
                        r.status === "partial" || r.status === "unavailable"
                          ? send("重新规划")
                          : clear()
                      }
                    >
                      {r.status === "partial" || r.status === "unavailable"
                        ? "重新查询"
                        : "新建行程"}
                    </button>
                  )
                )}
                {!panel && (
                  <Voice
                    demo={demo}
                    busy={busy}
                    revision={r ? r.session_id + "-" + r.revision : ""}
                    summary={summary}
                    canSave={good && allowed && !saved}
                    send={send}
                    save={confirm}
                    keyboard={() => setPanel("文字输入")}
                  />
                )}
              </>
            )}
          </aside>
        ) : (
          <aside>
            <div className="title">
              <h2>
                <Route />
                出行助手
              </h2>
              <button disabled={busy} onClick={clear}>
                <Plus />
                新会话
              </button>
            </div>
            <div className="scroll" key={(r?.session_id || "") + r?.revision}>
              {scene && (
                <div className="sceneLabel">
                  <Layers size={15} />
                  演示 · {scene}
                </div>
              )}
              {r && (
                <button
                  disabled={busy}
                  className="query"
                  onClick={() => setPanel("对话记录")}
                >
                  <span>{r.text}</span>
                  <small>第 {r.revision} 轮</small>
                </button>
              )}
              {err && (
                <p role="alert">
                  {err} <button onClick={() => list()}>查看历史</button>
                </p>
              )}
              {r ? (
                <>
                  <div className="headline">
                    <i />
                    {old
                      ? saved
                        ? "已保存快照"
                        : "历史版本"
                      : primary && id && id !== primary
                        ? "候选预览"
                        : status[r.status]}
                    {r.intent.deadline && (
                      <small>
                        <Clock3 />
                        {r.intent.deadline} 前到达
                      </small>
                    )}
                  </div>
                  <div className="tags">
                    {constraint && <span>{constraint}</span>}
                    {r.intent.max_extra_minutes != null && (
                      <span>绕行 ≤ {r.intent.max_extra_minutes} 分</span>
                    )}
                    {r.intent.deadline && route?.feasible && (
                      <span className="ontime">满足截止时间</span>
                    )}
                  </div>
                  {r.execution?.source === "probe-01" &&
                    primary === route?.id &&
                    route?.stops[0] === r.intent.pickup && (
                      <p className="reason">
                        先取件能在截止前到家。先充电是偏好，允许调整。
                      </p>
                    )}
                  {(!primary || !route?.feasible) && (
                    <p className="warn">
                      {!primary ? r.message : route.conflicts.join("，")}
                      {!primary &&
                        route?.conflicts.some(
                          (c) => !r.message.includes(c),
                        ) && (
                          <small>当前路线 · {route.conflicts.join("，")}</small>
                        )}
                    </p>
                  )}
                  {!!r.coverage?.failed && (
                    <div className="warn">
                      {r.coverage.total} 条经停路线中有 {r.coverage.failed}{" "}
                      条未能核算。{primary ? "仅推荐已验证可行的路线。" : ""}
                      {!old && (
                        <button
                          disabled={disabled}
                          onClick={() => send("重新规划")}
                        >
                          <RotateCw />
                          重新查询
                        </button>
                      )}
                    </div>
                  )}
                  {route && (
                    <>
                      <div className="stats">
                        <div>
                          <b>
                            {minutes(route.drive_seconds) + route.dwell_minutes}
                          </b>{" "}
                          分钟<small>行程总时长</small>
                        </div>
                        <div>
                          <b>{time(route.arrival)}</b>
                          <small>预计到达</small>
                        </div>
                        <div>
                          <b>+{minutes(route.extra_seconds)}</b> 分钟
                          <small>额外行车</small>
                        </div>
                      </div>
                      {timeline}
                      {route.station && (
                        <>
                          <h3>
                            充电站对比{" "}
                            <small>
                              {r.intent.max_extra_minutes != null
                                ? "最多绕行 " +
                                  r.intent.max_extra_minutes +
                                  " 分钟"
                                : "不限绕行"}
                            </small>
                          </h3>
                          <div className="choices">
                            {opts.map((o) => (
                              <button
                                aria-label={o.station}
                                title={o.station}
                                aria-pressed={o === route}
                                data-feasible={o.feasible}
                                key={o.id}
                                className={o === route ? "chosen" : ""}
                                onClick={() => setPreviewId(o.id)}
                              >
                                <strong>
                                  <Zap />
                                  {o.station}
                                </strong>
                                <small>
                                  绕行 {minutes(o.extra_seconds)} 分 ·{" "}
                                  {time(o.arrival)} 到达
                                </small>
                                <em>
                                  {!o.feasible
                                    ? "超限"
                                    : o.id === primary
                                      ? "推荐"
                                      : "可选"}
                                </em>
                              </button>
                            ))}
                          </div>
                        </>
                      )}
                      {!old && (
                        <button
                          className="primary"
                          disabled={
                            busy ||
                            (!!saved && route.id === primary) ||
                            !route.feasible
                          }
                          onClick={() =>
                            allowed
                              ? setPanel("确认行程")
                              : send(
                                  "选" +
                                    ["第一", "第二", "第三"][
                                      opts.indexOf(route)
                                    ] +
                                    "家",
                                )
                          }
                        >
                          {saved && route.id === primary ? (
                            <>
                              <Check />
                              已保存
                            </>
                          ) : route.id === primary || !route.feasible ? (
                            <>
                              <Bookmark />
                              确认行程
                            </>
                          ) : (
                            "选用并重新规划"
                          )}
                        </button>
                      )}
                      {r.warnings.length > 0 && (
                        <small className="warning">
                          {r.warnings.join(" ")}
                        </small>
                      )}
                    </>
                  )}
                </>
              ) : (
                <div className="empty">
                  <CarFront size={54} />
                  <h2>今天去哪儿？</h2>
                  <p>
                    {demo
                      ? "选择示例开始模拟规划"
                      : "告诉我目的地、经停需求和到达时间"}
                  </p>
                </div>
              )}
            </div>
            {old ? (
              <button
                disabled={busy}
                className="primary"
                onClick={() => guard(() => open(r!.session_id))}
              >
                恢复最新会话
              </button>
            ) : (
              <footer>
                <div className="quick">
                  {demo && r && route?.station && (
                    <button
                      disabled={disabled}
                      onClick={() => send("重新规划", "partial")}
                    >
                      模拟缺失
                    </button>
                  )}
                  {demo && !r && (
                    <>
                      <button onClick={() => send(full)}>取件充电回家</button>
                      <button onClick={() => send(example)}>
                        回执纠错演示
                      </button>
                    </>
                  )}
                  {!r && (
                    <button
                      onClick={() => send("回家，顺路找快充，最多绕10分钟")}
                    >
                      顺路快充
                    </button>
                  )}
                  {demo && r && (
                    <button
                      disabled={disabled}
                      onClick={() =>
                        send("重新规划", r.traffic ? "clear" : "traffic")
                      }
                    >
                      {r.traffic ? "恢复路况" : "模拟拥堵"}
                    </button>
                  )}
                  {hasPickup && (
                    <button
                      disabled={disabled}
                      onClick={() => send("快递明天拿，充电时间不变")}
                    >
                      取消取件
                    </button>
                  )}
                  {r && (
                    <button
                      disabled={disabled}
                      onClick={() => send("重新规划")}
                    >
                      <RotateCw />
                      重新规划
                    </button>
                  )}
                  {demo && (
                    <button onClick={() => setPanel("回放语句")}>示例</button>
                  )}
                </div>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    send(draft);
                  }}
                >
                  <input
                    aria-label="输入行程需求"
                    placeholder={
                      busy
                        ? "正在规划…"
                        : demo
                          ? "输入回放语句，或选择示例"
                          : "输入行程需求或修改计划…"
                    }
                    disabled={disabled}
                    maxLength={500}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                  />
                  <button
                    aria-label="发送"
                    disabled={disabled || !draft.trim()}
                  >
                    <Send />
                  </button>
                </form>
              </footer>
            )}
          </aside>
        )}
      </main>
      <dialog ref={dialog} onCancel={() => setPanel("")}>
        <div className="title">
          <h2>{panel}</h2>
          <button aria-label="关闭" onClick={() => setPanel("")}>
            <X />
          </button>
        </div>
        {panel === "文字输入" && (
          <>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                setPanel("");
                send(draft);
              }}
            >
              <input
                autoFocus
                aria-label="输入行程需求"
                placeholder="停车后输入行程需求"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                maxLength={500}
              />
              <button aria-label="发送" disabled={!draft.trim()}>
                <Send />
              </button>
            </form>
            {demo &&
              ["直接回家", "重新规划", "快递明天拿，充电时间不变"].map((t) => (
                <button
                  className="record"
                  key={t}
                  onClick={() => {
                    setPanel("");
                    send(t);
                  }}
                >
                  {t}
                </button>
              ))}
          </>
        )}
        {panel === "场景演示" && demo && (
          <>
            <p>
              每个场景独立创建本地会话，使用模拟路网。原会话可在历史中查看。
            </p>
            <div className="scenes">
              {scenes.map((s) => (
                <button
                  disabled={busy}
                  key={s.title}
                  aria-label={s.title}
                  onClick={() => runScene(s)}
                >
                  <s.icon />
                  <span>
                    <b>{s.title}</b>
                    <small>{s.info}</small>
                  </span>
                  <ArrowRight />
                </button>
              ))}
            </div>
          </>
        )}
        {panel === "确认行程" && route && (
          <>
            {timeline}
            <p>仅将当前方案保存到本机，不会启动导航、预约或支付。</p>
            <button className="primary" disabled={busy} onClick={confirm}>
              确认保存
            </button>
          </>
        )}
        {panel === "回放语句" &&
          [
            full,
            "顺路找快充，最多绕十分钟",
            "北京南站",
            "第二个太远了，换一家",
            "充电改成10分钟",
            "直接回家",
            "取消整个行程",
          ].map((t) => (
            <button
              className="record"
              key={t}
              onClick={() => {
                setDraft(t);
                setPanel("");
              }}
            >
              {t}
            </button>
          ))}
        {panel === "对话记录" &&
          turns.map((a) => (
            <section className="turn" key={a.revision}>
              <strong>
                {a.revision} · {a.text}
              </strong>
              <p>{a.message}</p>
              <button
                className="revisionLink"
                disabled={busy}
                onClick={() =>
                  guard(() => open(a.session_id, mode, a.revision))
                }
              >
                查看第 {a.revision} 轮路线与轨迹 <ArrowRight />
              </button>
            </section>
          ))}
        {(panel === "历史会话" || panel === "我的行程") &&
          (!items.length ? (
            <p>暂无记录</p>
          ) : (
            items.map((a) => (
              <div className="row" key={a.session_id + a.revision}>
                <button
                  className="record"
                  disabled={busy}
                  onClick={() =>
                    guard(
                      () => (
                        setScene(""),
                        open(
                          a.session_id,
                          mode,
                          a.route ? a.revision : undefined,
                        )
                      ),
                    )
                  }
                >
                  {a.route
                    ? [...a.route.stops, time(a.route.arrival) + " 到达"].join(
                        " → ",
                      )
                    : a.text}
                  <small>
                    {a.pending ? "待恢复" : "第 " + a.revision + " 轮"}{" "}
                    {a.saved_at?.slice(0, 16).replace("T", " ")}
                  </small>
                </button>
                {!a.route && (
                  <button
                    aria-label="删除会话"
                    disabled={busy}
                    onClick={() => {
                      if (window.confirm("删除此会话与关联的已保存行程？"))
                        guard(async () => {
                          await request(
                            base + a.session_id,
                            undefined,
                            "DELETE",
                          );
                          if (a.session_id === r?.session_id) clear();
                          setItems(items.filter((x) => x !== a));
                        });
                    }}
                  >
                    <Trash2 />
                  </button>
                )}
              </div>
            ))
          ))}
      </dialog>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
