import { Component } from "react";
import NumberFlow from "@number-flow/react";
import { ToggleGroup } from "@base-ui/react/toggle-group";
import { Toggle } from "@base-ui/react/toggle";
import { Tooltip } from "@base-ui/react/tooltip";
import { Popover } from "@base-ui/react/popover";
import { SRC, STACK, num, usd } from "../lib/format.js";
import { IconAlert, IconAlertCircle, IconCheckCircle, IconInfo } from "./icons.jsx";

// Live money values roll their digits (NumberFlow). Honors Reduce Motion by itself.
export function Money({ value, digits = 2 }) {
  if (value == null || !isFinite(value)) return <>{usd(value, digits)}</>;
  return <NumberFlow value={value} format={{ style: "currency", currency: "USD", minimumFractionDigits: digits, maximumFractionDigits: digits }} />;
}

export const Dot = ({ cls = "", style }) => <span className={`dot ${cls}`} style={style} />;
export const IDot = ({ cls = "", style, title }) => <span className={`dot ${cls}`} title={title} style={{ display: "inline-block", ...style }} />;
export const Sw = ({ c }) => <span className="sw" style={{ background: `var(${c})` }} />;
export const JobsN = ({ n, plus }) => <span className="nw">{num(n)}{plus ? "+" : ""} job{Number(n) === 1 ? "" : "s"}</span>;

export function PageHeader({ title, sub, meta }) {
  return (
    <div className="ph">
      <div><h1>{title}</h1>{sub ? <p>{sub}</p> : null}</div>
      {meta ? <div className="meta">{meta}</div> : null}
    </div>
  );
}

// Numbers ("$123,456.78", "97%", "141 W") shrink to fit on one line; words wrap.
const NUMERIC = /^[−+-]?\$?[\d.,]+\s?(%|W|GB|h|×)?$/;
export function Metric({ lbl, val, note, extra, valStyle, icon: Icon, tip }) {
  const fit = typeof val === "string" && NUMERIC.test(val);
  return (
    <div className="card metric">
      <div className="lbl">{Icon ? <Icon /> : null}{lbl}{tip ? <InfoTip>{tip}</InfoTip> : null}</div>
      <div className={`val${fit ? " fit" : ""}`} style={{ "--len": fit ? Math.max(val.length, 6) : undefined, ...valStyle }}>{val}</div>
      {extra}
      {note ? <div className="note">{note}</div> : null}
    </div>
  );
}

const BANNER_ICON = { bad: IconAlertCircle, warn: IconAlert, ok: IconCheckCircle, info: IconInfo, "": IconInfo };
export function Banner({ level = "info", title, children, style }) {
  const Icon = BANNER_ICON[level] || IconInfo;
  return (
    <div className={`banner ${level}`} style={style} role={level === "bad" ? "alert" : undefined}>
      <Icon /><div className="bd"><b>{title}</b>{children}</div>
    </div>
  );
}

export const Badge = ({ tone = "", dot, sm, square, wrap, children, style }) => (
  <span className={`badge ${tone}${dot ? " dotted" : ""}${sm ? " sm" : ""}${square ? " square" : ""}${wrap ? " wrap" : ""}`} style={style}>{children}</span>
);

export function Legend({ keys, vals, style }) {
  return (
    <div className="legend" style={style}>
      {keys.map((k) => <span key={k}><i style={{ background: `var(${SRC[k][1]})` }} />{SRC[k][0]}{vals ? <b>{vals[k]}</b> : null}</span>)}
    </div>
  );
}
export const LegendRaw = ({ items }) => (
  <div className="legend">{items.map(([c, l]) => <span key={l}><i style={{ background: `var(${c})` }} />{l}</span>)}</div>
);

export function SplitBar({ o, label = "Share of today's pay by source" }) {
  const t = STACK.reduce((s, k) => s + (o[k] || 0), 0) || 1;
  return (
    <div className="split" role="img" aria-label={label}>
      {["sandbox", "inference", "reward"].filter((k) => o[k] > 0).map((k) => <div key={k} style={{ width: `${Math.max(1.5, (o[k] / t) * 100)}%`, background: `var(${SRC[k][1]})` }} />)}
    </div>
  );
}

export const Bar = ({ pct, color, style }) => (
  <div className="bar" style={style}><div style={{ width: `${pct}%`, background: `var(${color})` }} /></div>
);

export function Check({ c }) {
  return (
    <div className="row" style={{ alignItems: "flex-start" }}>
      <div className="k strong" style={{ alignItems: "flex-start" }}>
        <span className={`dot ${c.level}`} style={{ marginTop: 7 }} />
        <div>{c.label}{c.detail ? <div className="small muted">{c.detail}</div> : null}{c.fix && c.level !== "ok" ? <div className="small" style={{ marginTop: 3 }}>{c.fix}</div> : null}</div>
      </div>
    </div>
  );
}

// Segmented control: base-ui ToggleGroup (one pressed at a time, arrow keys move between).
export function Seg({ value, options, onChange, label }) {
  return (
    <ToggleGroup className="seg" value={[value]} aria-label={label} onValueChange={(v) => { if (v && v.length) onChange(v[v.length - 1]); }}>
      {options.map(([v, l]) => <Toggle key={v} value={v}>{l}</Toggle>)}
    </ToggleGroup>
  );
}

// Tooltip (base-ui). A shared provider in main.jsx makes neighbours open instantly.
export function Tip({ content, children, side = "top" }) {
  if (!content) return children;
  return (
    <Tooltip.Root>
      <Tooltip.Trigger render={children} />
      <Tooltip.Portal>
        <Tooltip.Positioner className="tip-pos" side={side} sideOffset={6}>
          <Tooltip.Popup className="tip">{content}</Tooltip.Popup>
        </Tooltip.Positioner>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}
export const InfoTip = ({ children }) => (
  <Tip content={children}><button type="button" className="info-tip" aria-label="More info"><IconInfo /></button></Tip>
);

export function Md({ t }) {
  const parts = String(t ?? "").split(/`([^`]+)`/);
  return <>{parts.map((p, i) => i % 2 ? <code key={i} className="mono" style={{ background: "var(--card-2)", padding: "1px 5px", borderRadius: 5 }}>{p}</code> : p)}</>;
}

export const Pill = ({ cls, children, style }) => <span className={`pill ${cls}`} style={style}>{children}</span>;
export const SmallPill = ({ cls = "ok", children }) => <Badge tone={cls} sm>{children}</Badge>;

// Something whose details open on a tap, a click, Enter or a hover (2026-12-23). They used to sit in
// title attributes, which a phone never shows. The whole thing is the button.
export function Details({ className = "", title, body, children, side = "bottom" }) {
  return (
    <Popover.Root>
      <Popover.Trigger className={`details ${className}`} openOnHover delay={350}>{children}</Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner className="pop-pos" side={side} align="start" sideOffset={6} collisionPadding={12}>
          <Popover.Popup className="pop note">
            <Popover.Title render={<h4 />}>{title}</Popover.Title>
            {typeof body === "string" ? body.split("\n").map((l, i) => <p key={i}>{l}</p>) : body}
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}

// Loading skeleton shaped like a dashboard page (title, four tiles, a chart, two cards).
export function PageSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading">
      <div className="ph"><div style={{ width: "100%" }}><div className="sk" style={{ height: 24, width: 180 }} /><div className="sk sk-line" style={{ width: 320, maxWidth: "80%", marginTop: 12 }} /></div></div>
      <div className="grid g4">{[0, 1, 2, 3].map((i) => <div className="card" key={i}><div className="sk sk-line" style={{ width: "50%" }} /><div className="sk sk-val" /><div className="sk sk-line" style={{ width: "70%", marginTop: 12 }} /></div>)}</div>
      <div className="card mb"><div className="sk sk-line" style={{ width: 160 }} /><div className="sk sk-chart" /></div>
      <div className="grid g2e">{[0, 1].map((i) => <div className="card" key={i}><div className="sk sk-line" style={{ width: 140 }} />{[0, 1, 2, 3].map((j) => <div key={j} className="sk sk-line" style={{ marginTop: 18, width: `${90 - j * 12}%` }} />)}</div>)}</div>
    </div>
  );
}
export const ChartSkeleton = ({ h = 180 }) => <div className="sk sk-chart" style={{ height: h }} />;

// One page's error mustn't blank the whole dashboard (QA 2026-11-12: a single bad value took the
// app down). The header, tabs and status keep working; the page shows what broke and can retry.
export class PageGuard extends Component {
  constructor(props) { super(props); this.state = { error: null }; }
  static getDerivedStateFromError(error) { return { error }; }
  componentDidCatch(error, info) { console.error("page error", error, info && info.componentStack); }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <Banner level="warn" title="This page hit a problem">
        <p>Something in the data didn't look the way the page expected, so it stopped instead of showing wrong numbers. The other tabs still work.</p>
        <p className="small faint" style={{ overflowWrap: "anywhere" }}>{String(this.state.error && this.state.error.message || this.state.error)}</p>
        <button className="b sm" onClick={() => this.setState({ error: null })}>Try again</button>
      </Banner>
    );
  }
}
