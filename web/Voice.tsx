import { useEffect, useRef, useState } from "react";
import { Mic, MicOff, Volume2, Keyboard, AudioLines } from "lucide-react";

type Listener = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: (e: {
    resultIndex: number;
    results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>;
  }) => void;
  onerror: (e: { error: string }) => void;
  onend: () => void;
  start: () => void;
  abort: () => void;
};
type Engine = new () => Listener;
const browser = window as Window & {
  SpeechRecognition?: Engine;
  webkitSpeechRecognition?: Engine;
};
const Recognition =
  browser.SpeechRecognition || browser.webkitSpeechRecognition;
type Props = {
  demo: boolean;
  busy: boolean;
  revision: string;
  summary: string;
  canSave: boolean;
  send: (text: string) => void;
  save: () => void;
  keyboard: () => void;
};
const samples: Record<string, string> = {
  回家: "直接回家",
  带我回家: "直接回家",
  直接回家: "直接回家",
  回家顺路找快充最多绕十分钟: "回家，顺路找快充，最多绕10分钟",
  回家顺路找快充最多绕10分钟: "回家，顺路找快充，最多绕10分钟",
  取消取件: "快递明天拿，充电时间不变",
  不取快递了: "快递明天拿，充电时间不变",
  取消行程: "取消整个行程",
  重新规划: "重新规划",
  充电改成十分钟: "充电改成10分钟",
  充电改成10分钟: "充电改成10分钟",
};
type Phase = "off" | "listen" | "wake" | "speaking" | "pending";
export function Voice(p: Props) {
  const [phase, setPhase] = useState<Phase>("off");
  const [tip, setTip] = useState("");
  const [enabled, setEnabled] = useState(false);
  const hotUntil = useRef(0),
    offer = useRef(""),
    speaker = useRef(0);
  const active = useRef<Listener | null>(null);
  const current = useRef(p);
  current.current = p;
  const on = useRef(false);
  function abort() {
    const rec = active.current;
    active.current = null;
    rec?.abort();
  }
  function stop(reason = "") {
    on.current = false;
    setEnabled(false);
    offer.current = "";
    speaker.current++;
    abort();
    window.speechSynthesis?.cancel();
    setPhase("off");
    setTip(reason);
  }
  function listen() {
    hotUntil.current = Date.now() + 10000;
    setPhase("listen");
  }
  function speak(text: string, provide = false, follow = false) {
    abort();
    offer.current = "";
    const id = ++speaker.current;
    const token = current.current.revision;
    const synth = window.speechSynthesis;
    if (!synth || !window.SpeechSynthesisUtterance) {
      stop("无法播报，请停车后使用文字");
      return;
    }
    synth.cancel();
    setPhase("speaking");
    setTip("");
    const ask = provide && on.current && current.current.canSave;
    const u = new SpeechSynthesisUtterance(
      text.replace(/[。]+$/, "") + (ask ? "。要保存，请说确认保存。" : ""),
    );
    u.lang = "zh-CN";
    u.onend = () => {
      if (id !== speaker.current) return;
      if (!on.current) {
        setPhase("off");
        return;
      }
      if (ask && token === current.current.revision) offer.current = token;
      if (ask || follow) listen();
      else setPhase("wake");
    };
    u.onerror = () => {
      if (id === speaker.current) stop("播报不可用，请检查系统语音设置");
    };
    synth.speak(u);
  }
  function start() {
    if (current.current.busy || on.current) return;
    if (!Recognition) {
      setTip("浏览器不支持语音识别，请用 Edge 或 Chrome，或停车后打字");
      return;
    }
    speaker.current++;
    window.speechSynthesis?.cancel();
    on.current = true;
    setEnabled(true);
    setTip("");
    listen();
  }
  function command(raw: string) {
    const now = current.current;
    const text = raw.trim().replace(/^[，。！？,!?\s]+|[，。！？,!?\s]+$/g, "");
    const clean = text.replace(/[，。！？,!?\s]/g, "");
    const wake = /^你好车[机基鸡]/.test(clean);
    if (
      !wake &&
      Date.now() > hotUntil.current &&
      !/^(关闭语音|退出语音|停止监听)$/.test(clean)
    ) {
      offer.current = "";
      setPhase("wake");
      return;
    }
    const words = clean.replace(/^你好车[机基鸡]/, "");
    const valid =
      offer.current === now.revision &&
      !!offer.current &&
      now.canSave &&
      Date.now() <= hotUntil.current;
    offer.current = "";
    hotUntil.current = 0;
    if (!words) {
      speak("我在，请说。", false, true);
      return;
    }
    if (/^(关闭语音|退出语音|停止监听)$/.test(words)) {
      stop();
      return;
    }
    if (/^(不用了|不保存|取消保存|算了|取消)$/.test(words)) {
      speak("好的。");
      return;
    }
    if (/^(重播|再说一遍|播报行程|读一下行程|重复一遍)$/.test(words)) {
      speak(now.summary, true);
      return;
    }
    if (/^(确认保存|确认行程|保存行程|确认|保存)$/.test(words)) {
      if (valid && words === "确认保存") {
        setPhase("pending");
        now.save();
      } else speak(now.summary, true);
      return;
    }
    if (words.includes("保存") || words.includes("确认")) {
      speak("没有保存。");
      return;
    }
    const request = now.demo
      ? samples[words] || words
      : text.replace(/^你\s*好\s*车\s*[机基鸡][，。！？,!?\s]*/, "");
    if (!request || request.length > 500) {
      speak("请简短说出行程。", false, true);
      return;
    }
    setPhase("pending");
    now.send(request);
  }
  const handlers = useRef({ command, stop, start, speak });
  handlers.current = { command, stop, start, speak };
  useEffect(() => {
    if (phase === "pending" && !p.busy) {
      handlers.current.speak(p.summary, true);
    }
  }, [phase, p.busy, p.revision, p.summary]);
  useEffect(() => {
    if (
      !Recognition ||
      !enabled ||
      p.busy ||
      (phase !== "listen" && phase !== "wake")
    )
      return;
    let ended = false,
      timer = 0,
      empty = 0;
    const expire =
      phase === "listen"
        ? window.setTimeout(
            () => {
              offer.current = "";
              setPhase("wake");
            },
            Math.max(0, hotUntil.current - Date.now()),
          )
        : 0;
    function begin() {
      if (ended || !on.current || current.current.busy || document.hidden)
        return;
      try {
        const rec = new Recognition!();
        active.current = rec;
        rec.lang = "zh-CN";
        rec.continuous = true;
        rec.interimResults = false;
        rec.onresult = (e) => {
          if (active.current !== rec || current.current.busy) return;
          const result = e.results[e.resultIndex];
          if (!result?.isFinal || !result[0].transcript.trim()) return;
          empty = 0;
          handlers.current.command(result[0].transcript);
        };
        rec.onerror = (e) => {
          if (active.current !== rec || e.error === "no-speech") return;
          handlers.current.stop(
            (
              {
                "not-allowed": "麦克风未授权，请停车后允许访问",
                "service-not-allowed": "识别服务未获授权，请更换浏览器",
                "audio-capture": "麦克风不可用",
                network: "识别服务连接失败，请换用系统听写",
              } as Record<string, string>
            )[e.error] || "语音识别已中断",
          );
        };
        const started = Date.now();
        rec.onend = () => {
          if (ended || active.current !== rec) return;
          active.current = null;
          empty = Date.now() - started < 1200 ? empty + 1 : 0;
          if (empty >= 3) {
            handlers.current.stop("识别服务不可用，请换用系统听写");
            return;
          }
          timer = window.setTimeout(begin, 350);
        };
        rec.start();
      } catch {
        handlers.current.stop("无法启动，请检查麦克风权限");
      }
    }
    begin();
    return () => {
      ended = true;
      window.clearTimeout(timer);
      window.clearTimeout(expire);
      abort();
    };
  }, [phase, enabled, p.busy]);
  useEffect(() => {
    function hidden() {
      if (document.hidden) handlers.current.stop();
    }
    function key(e: KeyboardEvent) {
      if (
        e.repeat ||
        e.altKey ||
        e.ctrlKey ||
        e.metaKey ||
        e.code !== "Space" ||
        (e.target as HTMLElement).closest(
          "button,input,textarea,[contenteditable]",
        )
      )
        return;
      e.preventDefault();
      if (on.current) handlers.current.stop();
      else handlers.current.start();
    }
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("visibilitychange", hidden);
      window.removeEventListener("keydown", key);
      handlers.current.stop();
    };
  }, []);
  const caption = {
    off: "开启免提",
    listen: "请说话",
    wake: "说「你好车机」唤醒",
    pending: "规划中",
    speaking: "正在播报",
  }[phase];
  return (
    <div className="voice">
      <div className="voiceActions">
        <button
          aria-label="播报行程"
          disabled={p.busy}
          onClick={() => speak(p.summary, true)}
        >
          <Volume2 />
          播报
        </button>
        <button
          className={"microphone " + phase}
          disabled={p.busy && !enabled}
          aria-pressed={enabled}
          onClick={() => (enabled ? stop() : start())}
        >
          {enabled ? (
            phase === "speaking" ? (
              <AudioLines />
            ) : (
              <MicOff />
            )
          ) : (
            <Mic />
          )}
          {enabled ? "关闭免提" : "开启免提"}
        </button>
        <button
          aria-label="文字输入"
          disabled={p.busy}
          onClick={() => {
            stop();
            p.keyboard();
          }}
        >
          <Keyboard />
          文字
        </button>
      </div>
      <div role="status" className={tip ? "voiceError" : ""}>
        {tip ||
          (phase === "off"
            ? "空格键开启 · 浏览器识别可能联网"
            : caption +
              (phase === "listen"
                ? offer.current
                  ? " · “确认保存”"
                  : " · 例如“直接回家”"
                : ""))}
      </div>
    </div>
  );
}
