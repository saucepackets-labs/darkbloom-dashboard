import { useEffect, useState } from "react";
import { Dialog } from "@base-ui/react/dialog";
import { toast } from "sonner";
import { fetchSettings, saveSettings } from "../lib/data.js";
import { fields, startValues, changes } from "../lib/edit.js";
import { here } from "../lib/mac.js";

// The saved settings, or null when this server can't change them (then no button shows).
export function useSettings() {
  const [S, setS] = useState(null);
  useEffect(() => { let on = true; fetchSettings().then((s) => { if (on) setS(s); }); return () => { on = false; }; }, []);
  return [S, setS];
}

// A button that opens the form. all: every setting, else only the prices.
export function SettingsButton({ settings, onSaved, macs, all = false, children }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  if (!settings) return null;
  const show = (o) => {
    setOpen(o); setErr(null);
    if (o) { const F = fields(settings, macs, all); setForm({ F, vals: startValues(F) }); }
  };
  const submit = async (e) => {
    e.preventDefault();
    const c = changes(form.F, form.vals);
    if (c.error) { setErr(c); document.getElementById("set-" + c.key)?.focus(); return; }
    if (!Object.keys(c.body).length) { setOpen(false); return; }
    setBusy(true); setErr(null);
    try {
      onSaved(await saveSettings(c.body));
      setOpen(false);
      if ("name" in c.body || "drives" in c.body || "leaderboard_label" in c.body) { location.reload(); return; }   // these are written into the page itself
      toast.success("Saved", { description: "Every page shows it within about 5 minutes." });
    } catch (x) {
      setErr({ error: x instanceof TypeError ? here("Couldn't reach the Studio. Nothing was saved.") : x.message });
    } finally { setBusy(false); }
  };
  const secs = form ? [...new Set(form.F.map((f) => f.sec))] : [];
  return (
    <Dialog.Root open={open} onOpenChange={show}>
      <Dialog.Trigger className="b sm">{children}</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Backdrop className="dlg-backdrop" />
        <Dialog.Popup className="dlg set">
          <Dialog.Title render={<h3 />}>{all ? "Settings" : "Payoff and power"}</Dialog.Title>
          <Dialog.Description render={<p />}>These only change what the dashboard shows. Nothing here touches Darkbloom.</Dialog.Description>
          {form ? <form onSubmit={submit} noValidate>
            <div className="set-body">
              {secs.map((s) => <fieldset key={s}>{all ? <legend>{s}</legend> : null}
                {form.F.filter((f) => f.sec === s).map((f) => {
                  const id = "set-" + f.key, bad = err && err.key === f.key;
                  return <div className="set-f" key={f.key}>
                    <label htmlFor={id}>{f.label}</label>
                    <input id={id} value={form.vals[f.key]} placeholder={f.ph || (f.kind === "price" ? "Not set" : "")} inputMode={f.kind === "price" ? "decimal" : undefined}
                      maxLength={f.kind === "price" ? 14 : f.most || 40} autoComplete="off" aria-invalid={bad || undefined} aria-describedby={bad || f.hint ? id + "-h" : undefined}
                      onChange={(e) => { const v = e.target.value; setForm((o) => ({ ...o, vals: { ...o.vals, [f.key]: v } })); if (bad) setErr(null); }} />
                    {bad || f.hint ? <div id={id + "-h"} className={bad ? "set-bad" : "faint small"}>{bad ? err.error : f.hint}</div> : null}
                  </div>;
                })}</fieldset>)}
            </div>
            {err && !err.key ? <div className="set-bad" role="alert">{err.error}</div> : null}
            <div className="btns"><Dialog.Close className="b" type="button">Cancel</Dialog.Close><button className="b primary" disabled={busy}>{busy ? "Saving" : "Save"}</button></div>
          </form> : null}
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
