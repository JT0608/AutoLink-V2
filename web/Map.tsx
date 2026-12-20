import { useState, useRef } from "react";
import {
  Plus,
  Minus,
  LocateFixed,
  Navigation2,
  Zap,
  House,
  Package,
  Flag,
} from "lucide-react";
type XY = [number, number];
export type Geometry = { names: string[]; points: XY[]; line: XY[] };
const blocks = Array.from({ length: 120 }, (_, i) => {
  const x = (i % 12) * 100 - 120,
    y = Math.floor(i / 12) * 100 - 115;
  return (
    <g
      key={i}
      transform={
        "translate(" +
        x +
        " " +
        y +
        ") rotate(" +
        [0, 6, -8, 0, 0, 12][(i * 13 + Math.floor(i / 12)) % 6] +
        ")"
      }
    >
      <rect
        width="96"
        height="96"
        fill={i % 13 === 0 ? "#163837" : "#182839"}
        rx="5"
      />
      <path
        d={"M0 31H96M0 67H96M" + (27 + (i % 4) * 8) + " 0V96M77 0V96"}
        stroke="#243649"
        strokeWidth="2"
      />
    </g>
  );
});
const roads = [
  "M-50 128H248Q265 128 284 104L320 66H716Q742 66 770 40L872 -45",
  "M80 760V185Q80 162 105 162H609Q637 162 637 135V-50",
  "M-80 392L260 386Q284 386 284 364V235Q284 214 307 214H550Q573 214 573 235V389Q573 414 545 414H307Q284 414 284 390",
  "M-20 530H99Q127 530 127 502V302Q127 275 154 275H711Q742 275 742 306V497Q742 519 719 519H479L334 630H-40",
  "M-60 570L223 570Q250 570 250 543V-40",
  "M-20 220L169 218L381 -50M-30 711L232 465H534L875 692M540 780V502L688 350H960",
  "M425 -40V760M-20 334H950M-60 95L495 645H976",
  "M810 -60V177Q810 203 792 219L625 385L620 790M-60 684L711 -65",
  "M-10 480L185 478Q205 478 205 451V368L358 216V-30M485 731V570L933 566",
  "M706 -40V192L512 360V720M-20 38H1000",
];
function City() {
  return (
    <g>
      <g fill="#293d50">
        <rect x="-600" y="-600" width="2100" height="2000" />
        {blocks}
      </g>
      <rect
        x="-900"
        y="-700"
        width="2700"
        height="2300"
        fill="url(#blocks)"
        opacity=".58"
      />
      <path
        fill="none"
        d="M-80 33 Q143 27 192 132T406 305T653 437T1000 490"
        stroke="#0d435d"
        strokeWidth="23"
      />
      <g fill="#154762">
        <ellipse
          cx="186"
          cy="130"
          rx="48"
          ry="24"
          transform="rotate(45 186 130)"
        />
        <ellipse cx="646" cy="421" rx="55" ry="21" />
      </g>
      {[10, 5].map((w) => (
        <g
          key={w}
          fill="none"
          stroke={w === 10 ? "#132335" : "#35485b"}
          strokeWidth={w}
        >
          {roads.map((d) => (
            <path key={d} d={d} />
          ))}
        </g>
      ))}
      {[
        [173, 293, "海淀区"],
        [473, 508, "西城区"],
        [714, 318, "东城区"],
        [650, 603, "丰台区"],
        [535, 121, "朝阳区"],
      ].map(([x, y, t]) => (
        <text
          key={t}
          x={x}
          y={y}
          fill="#8194a8"
          fontSize="16"
          letterSpacing="5"
        >
          {t}
        </text>
      ))}
      {[
        [330, 155, "北三环中路"],
        [130, 378, "西直门外大街"],
        [590, 267, "北二环"],
        [321, 562, "复兴门内大街"],
        [687, 510, "广渠门内大街"],
        [280, 637, "南二环"],
      ].map(([x, y, t]) => (
        <text key={t} x={x} y={y} fontSize="12" fill="#778aa3">
          {t}
        </text>
      ))}
    </g>
  );
}
function project(gs: Geometry[]) {
  const a = gs.flatMap((g) => g.points.concat(g.line)),
    xs = a.map((p) => p[0]),
    ys = a.map((p) => p[1]);
  const l = Math.min(...xs),
    r = Math.max(...xs),
    b = Math.min(...ys),
    t = Math.max(...ys);
  const s = Math.min(
    585 / Math.max(r - l, 0.0001),
    376 / Math.max(t - b, 0.0001),
  );
  return ([x, y]: XY): XY => [
    450 + (x - (l + r) / 2) * s,
    340 - (y - (b + t) / 2) * s,
  ];
}
export function MapView({
  geo,
  alternatives,
  select,
  demo,
  station,
  conflict,
}: {
  geo?: Geometry;
  alternatives: {
    id: string;
    geometry: Geometry;
    station: string;
    feasible: boolean;
  }[];
  select: (id: string) => void;
  demo: boolean;
  station?: string;
  conflict: boolean;
}) {
  const [zoom, setZoom] = useState(1),
    [offset, setOffset] = useState([0, 0]),
    drag = useRef<number[]>([]);
  const transform = geo
    ? project([geo, ...alternatives.map((a) => a.geometry)])
    : null;
  function geometry(g: Geometry | undefined, stop?: string) {
    const pts: XY[] = !g
      ? []
      : g.points.map((pt, i) =>
          !demo
            ? transform!(pt)
            : !i
              ? [742, 484]
              : i === g.points.length - 1
                ? [158, 176]
                : g.names[i] === stop
                  ? stop === "快充 A"
                    ? [273, 368]
                    : [430, 256]
                  : [573, 414],
        );
    const line = !demo && g?.line.length ? g.line.map(transform!) : pts;
    const path = line
      .map(([x, y], i) => {
        if (!i) return "M" + x + " " + y;
        if (!demo) return " L" + x + " " + y;
        // When the station comes first, use a separate return road below the pickup.
        if (i === 3 && line[2][0] === 573)
          return " V505 Q573 520 558 520 H173 Q158 520 158 505 V176";
        const [a, b] = line[i - 1];
        const turn =
          i === 1 ? 666 : x === 158 ? (a === 273 ? 201 : 306) : (x + a) / 2;
        const h = Math.sign(turn - a) * 14,
          v = Math.sign(y - b) * Math.min(Math.abs(y - b) / 2, 14),
          end = Math.sign(x - turn) * 14;
        return (
          " H" +
          (turn - h) +
          " Q" +
          turn +
          " " +
          b +
          " " +
          turn +
          " " +
          (b + v) +
          " V" +
          (y - v) +
          " Q" +
          turn +
          " " +
          y +
          " " +
          (turn + end) +
          " " +
          y +
          " H" +
          x
        );
      })
      .join("");
    return { pts, path };
  }
  const { pts, path } = geometry(geo, station);
  const others = alternatives.map((a) => ({
    ...a,
    ...geometry(a.geometry, a.station),
  }));
  const color = conflict ? "#ffb75b" : "#39e3ff";
  return (
    <section className="map">
      <svg
        className="city"
        viewBox="0 0 900 710"
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = [e.clientX, e.clientY, ...offset];
        }}
        onPointerMove={(e) => {
          if (!e.currentTarget.hasPointerCapture(e.pointerId)) return;
          const [x, y, a, b] = drag.current,
            k = e.currentTarget.getScreenCTM()!.a;
          setOffset([a + (e.clientX - x) / k, b + (e.clientY - y) / k]);
        }}
      >
        <defs>
          <pattern
            id="blocks"
            width="100"
            height="100"
            x="-20"
            y="-15"
            patternUnits="userSpaceOnUse"
          >
            <path
              fill="#213449"
              d="M6 6h27v19H6z M38 6h32v19H38z M6 38h20v23H6z M32 38h38v23H32z M5 74h40v16H5z M51 74h19v16H51z M82 6h9v57h-9z"
            />
          </pattern>
          <filter id="halo">
            <feGaussianBlur stdDeviation="7" />
          </filter>
          <pattern
            id="grid"
            width="45"
            height="45"
            patternUnits="userSpaceOnUse"
          >
            <path d="M0 45V0H45" fill="none" stroke="#25374b" strokeWidth="2" />
          </pattern>
        </defs>
        <g
          transform={
            "translate(" +
            offset.join(" ") +
            ") translate(450 355) scale(" +
            zoom +
            ") translate(-450 -355)"
          }
        >
          {demo ? (
            <City />
          ) : (
            <rect
              x="-2000"
              y="-2000"
              width="5000"
              height="5000"
              fill="url(#grid)"
            />
          )}
          {others.map((a) => (
            <path
              key={a.id}
              className="alternative"
              d={a.path}
              stroke={a.feasible ? "#95acc7" : "#e4a765"}
              fill="none"
              strokeWidth="5"
              strokeDasharray="10 8"
            />
          ))}
          {[20, 13, 7, 2].map((w) => (
            <path
              key={w}
              className="activePath"
              pointerEvents="none"
              d={path}
              stroke={w === 13 ? "#052238" : w === 2 ? "white" : color}
              strokeWidth={w}
              opacity={w === 2 ? 0.72 : 1}
              filter={w === 20 ? "url(#halo)" : undefined}
              fill="none"
              strokeLinejoin="round"
              strokeLinecap="round"
              strokeDasharray={w === 2 ? "7 15" : undefined}
            />
          ))}
          {others.map((a) => {
            const ix = a.geometry.names.findIndex(
              (s, i) => i > 0 && s === a.station,
            );
            if (ix < 0) return null;
            const [x, y] = a.pts[ix];
            return (
              <g
                key={a.id}
                tabIndex={0}
                role="button"
                aria-label={"预览" + a.station}
                className="otherPin"
                transform={
                  "translate(" + x + " " + y + ") scale(" + 1 / zoom + ")"
                }
                onPointerDown={(e) => e.stopPropagation()}
                onClick={() => select(a.id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    select(a.id);
                  }
                }}
              >
                <rect
                  x="-56"
                  y="-19"
                  rx="17"
                  width="112"
                  height="38"
                  fill="#152337"
                  stroke={a.feasible ? "#95acc7" : "#e4a765"}
                  strokeWidth="2"
                />
                <Zap
                  size="18"
                  x="-45"
                  y="-9"
                  color={a.feasible ? "#95acc7" : "#e4a765"}
                />
                <text
                  textAnchor="middle"
                  x="9"
                  y="6"
                  fontSize="17"
                  fill="#e8f1ff"
                >
                  {a.station.slice(0, 5)}
                </text>
              </g>
            );
          })}
          {pts.map(([x, y], i) => {
            const name = geo!.names[i],
              end = i === pts.length - 1,
              Icon = !i
                ? Navigation2
                : end
                  ? name === "家"
                    ? House
                    : Flag
                  : name === station
                    ? Zap
                    : Package;
            const c = !i
              ? "#48baff"
              : end
                ? "#e7f4ff"
                : name === station
                  ? "#53efbe"
                  : "#ffba72";
            return (
              <g
                key={i}
                transform={
                  "translate(" + x + " " + y + ") scale(" + 1 / zoom + ")"
                }
              >
                <title>{name}</title>
                <circle r="31" fill={c} opacity=".15" />
                <circle r="21" fill={c} stroke="#0c1828" strokeWidth="4" />
                <Icon
                  x="-11"
                  y="-11"
                  size={22}
                  color="#0d2132"
                  fill={!i ? "#0d2132" : "none"}
                  transform={!i ? "rotate(-50)" : undefined}
                />
                <rect
                  x="-59"
                  y="-67"
                  rx="9"
                  width="118"
                  height="34"
                  fill="#0d1929"
                  stroke="#415269"
                />
                <text y="-44" fill="white" textAnchor="middle" fontSize="16">
                  {name.length > 6 ? name.slice(0, 5) + "…" : name}
                </text>
              </g>
            );
          })}
        </g>
      </svg>
      <div className="maplabel">
        <i />
        {demo
          ? "北京 · 模拟路网"
          : geo?.line.length
            ? "高德 · 道路轨迹"
            : "经停点连线示意"}
      </div>
      {others.length > 0 && (
        <div className="legend" data-conflict={conflict}>
          <span />
          当前路线
          <span />
          其他方案
        </div>
      )}
      <div className="zoom">
        <button
          aria-label="放大"
          onClick={() => setZoom(Math.min(4, zoom * 1.3))}
        >
          <Plus />
        </button>
        <button
          aria-label="缩小"
          onClick={() => setZoom(Math.max(0.65, zoom / 1.3))}
        >
          <Minus />
        </button>
        <button
          aria-label="居中"
          onClick={() => {
            setZoom(1);
            setOffset([0, 0]);
          }}
        >
          <LocateFixed />
        </button>
      </div>
    </section>
  );
}
