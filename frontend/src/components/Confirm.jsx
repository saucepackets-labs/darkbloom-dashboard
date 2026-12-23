import { createContext, useCallback, useContext, useRef, useState } from "react";
import { AlertDialog } from "@base-ui/react/alert-dialog";

// A promise-returning confirm() built on base-ui's AlertDialog (focus trap, Escape, focus
// return to the button that opened it). Replaces window.confirm before Control actions.
const Ctx = createContext(async () => false);
export const useConfirm = () => useContext(Ctx);

export function ConfirmProvider({ children }) {
  const [req, setReq] = useState(null);
  const [open, setOpen] = useState(false);
  const resolver = useRef(null);
  const confirm = useCallback((r) => new Promise((resolve) => { resolver.current = resolve; setReq(r); setOpen(true); }), []);
  const finish = (ok) => { setOpen(false); const r = resolver.current; resolver.current = null; r && r(ok); };
  return (
    <Ctx.Provider value={confirm}>
      {children}
      <AlertDialog.Root open={open} onOpenChange={(o) => { if (!o) finish(false); }}>
        <AlertDialog.Portal>
          <AlertDialog.Backdrop className="dlg-backdrop" />
          <AlertDialog.Popup className="dlg">
            <AlertDialog.Title render={<h3 />}>{req && req.title}</AlertDialog.Title>
            <AlertDialog.Description render={<p />}>{req && req.body}</AlertDialog.Description>
            <div className="btns">
              <AlertDialog.Close className="b">Cancel</AlertDialog.Close>
              <button className="b primary" onClick={() => finish(true)}>{(req && req.action) || "OK"}</button>
            </div>
          </AlertDialog.Popup>
        </AlertDialog.Portal>
      </AlertDialog.Root>
    </Ctx.Provider>
  );
}
